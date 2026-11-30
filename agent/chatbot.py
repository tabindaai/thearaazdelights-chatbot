"""
Gemini AI Agent Chatbot Orchestrator.

Integrates:
- Google GenAI SDK (google-genai)
- Dynamic System Instruction with Runtime Context
- Function/Tool Calling
- Input and Output Guardrails
- Session Memory and State Transitions
"""

import os
import re
import asyncio
import logging
from typing import Dict, Any, Tuple, Optional
import time as _time
from dotenv import load_dotenv
from agent.mcp_client import call_mcp_tool

from google import genai
from google.genai import types

from agent.memory import memory_manager, SessionMemory, ConversationState
from agent.prompts import build_system_prompt
from agent.guardrails import Guardrails
from agent.tools import AgentTools

load_dotenv()

logger = logging.getLogger("agent.chatbot")
logger.setLevel(logging.INFO)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")


class RestaurantChatbotAgent:
    """Orchestrates conversations, memory, guardrails, and Gemini tool calling."""

    def __init__(self, api_key: Optional[str] = None, model: str = GEMINI_MODEL):
        self.api_key = api_key or GEMINI_API_KEY
        self.model = model
        self._client: Optional[genai.Client] = None

    def _get_genai_client(self) -> Optional[genai.Client]:
        """Instantiate official GenAI client if a valid key exists, reusing connection pool."""
        if not self.api_key or self.api_key == "your_gemini_api_key_here":
            return None
        if self._client is None:
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    async def process_message(self, session_id: str, user_message: str) -> Tuple[str, str, Optional[str]]:
        """
        Main entry point for processing a customer message.
        Returns:
            (reply_text, current_state, reservation_id_if_confirmed)
        """
        _t_total_start = _time.perf_counter()

        # 1. Input Guardrail: Validate message length, whitespace, and injection
        _t0 = _time.perf_counter()
        is_valid, error_msg, sanitized_text = Guardrails.validate_user_input(user_message)
        session = memory_manager.get_or_create(session_id)
        _t_guardrails = (_time.perf_counter() - _t0) * 1000

        if not is_valid:
            logger.info(f"[PERF] session='{session_id}' path=INVALID guardrails={_t_guardrails:.1f}ms total={(_time.perf_counter() - _t_total_start)*1000:.1f}ms")
            return error_msg, session.state.value, session.last_confirmed_reservation_id

        # Fast greeting response for pure greetings without booking details (< 5ms response time)
        norm_greeting = sanitized_text.lower().strip().rstrip("!.,? ")
        pure_greetings = {"hi", "hii", "hello", "hey", "namaste", "good morning", "good afternoon", "good evening"}
        if (
            session.state == ConversationState.START
            and norm_greeting in pure_greetings
            and not session.draft.reservation_date
            and not session.draft.guest_count
        ):
            greeting_reply = (
                "Hello! Welcome to The Araaz Delights. I am Aria, your AI Reservation Concierge. "
                "How may I assist you with your table booking today?"
            )
            session.add_user_message(sanitized_text)
            session.add_model_message(greeting_reply)
            logger.info(f"[PERF] session='{session_id}' path=GREETING guardrails={_t_guardrails:.1f}ms total={(_time.perf_counter() - _t_total_start)*1000:.1f}ms")
            return greeting_reply, session.state.value, session.last_confirmed_reservation_id
       
        

        # 2. Duplicate Booking Safeguard: If already confirmed
       
        # 2. Handle messages after a reservation is confirmed
        if (
            session.state == ConversationState.RESERVATION_CONFIRMED
            and session.last_confirmed_reservation_id
        ):
            message = sanitized_text.lower().strip()
            normalized = message.rstrip("!.,? ")

            # Farewell / closing messages after confirmation → warm, varied goodbye (deterministic, no LLM)
            if Guardrails.is_closing_message(sanitized_text):
                guest_name = session.draft.customer_name or "there"
                
                # Check previous bot message to avoid repetitive replies
                last_bot_text = ""
                for m in reversed(session.history):
                    if m.get("role") == "model" and m.get("parts"):
                        last_bot_text = m["parts"][0].get("text", "").lower()
                        break

                is_gratitude = any(w in normalized for w in ("thank", "thanks", "thx", "ty", "appreciate"))
                is_take_care = any(w in normalized for w in ("take care", "you too", "see you", "bye", "goodbye"))

                if is_take_care:
                    farewell_reply = (
                        f"Thank you, {guest_name}! You take care as well, and we look forward to welcoming you soon at The Araaz Delights! 😊"
                    )
                elif is_gratitude:
                    # Provide natural variation if the user repeatedly says thanks
                    if "you're very welcome" in last_bot_text or "it is our absolute pleasure" in last_bot_text:
                        farewell_reply = (
                            f"We can't wait to host you, {guest_name}! Have a wonderful day ahead! 🍽️✨"
                        )
                    elif "look forward to welcoming you" in last_bot_text:
                        farewell_reply = (
                            f"You're very welcome, {guest_name}! It's our absolute pleasure. See you soon! 😊"
                        )
                    else:
                        farewell_reply = (
                            f"You're very welcome, {guest_name}! We look forward to welcoming you at The Araaz Delights. Have a wonderful day! 😊"
                        )
                else:
                    farewell_reply = (
                        f"All set, {guest_name}! We look forward to seeing you at The Araaz Delights. Have a great day ahead! 😊"
                    )

                session.add_user_message(sanitized_text)
                session.add_model_message(farewell_reply)
                logger.info(f"[PERF] session='{session_id}' path=CLOSING guardrails={_t_guardrails:.1f}ms total={(_time.perf_counter() - _t_total_start)*1000:.1f}ms")
                return farewell_reply, session.state.value, session.last_confirmed_reservation_id

            # Show existing booking details only for explicit status requests
            status_phrases = [
                "booking status",
                "reservation status",
                "show my reservation",
                "show my booking",
                "booking details",
                "reservation details",
                "my reservation details",
            ]

            if any(phrase in message for phrase in status_phrases) or Guardrails.is_affirmative_confirmation(sanitized_text):
                already_booked_reply = (
                    f"Your reservation is already confirmed!\n\n"
                    f"**Reservation ID:** `{session.last_confirmed_reservation_id}`\n"
                    f"**Name:** {session.draft.customer_name}\n"
                    f"**Date:** {session.draft.reservation_date}\n"
                    f"**Time:** {session.draft.reservation_time}\n"
                    f"**Party Size:** {session.draft.guest_count} guests\n"
                    "Please let me know if you need any further assistance."
                )
                session.add_user_message(sanitized_text)
                session.add_model_message(already_booked_reply)
                logger.info(f"[PERF] session='{session_id}' path=STATUS guardrails={_t_guardrails:.1f}ms total={(_time.perf_counter() - _t_total_start)*1000:.1f}ms")
                return already_booked_reply, session.state.value, session.last_confirmed_reservation_id


        # 3. Context-Aware Deterministic Confirmation Handling in Python
        tools_instance = AgentTools(session)
        is_awaiting_confirmation = session.state in (
            ConversationState.AWAITING_CUSTOMER_CONFIRMATION,
            ConversationState.SLOT_AVAILABLE,
        )
        has_all_details = session.draft.has_required_booking_fields()
        is_affirmative = Guardrails.is_affirmative_confirmation(sanitized_text)

        if is_awaiting_confirmation and has_all_details and is_affirmative:
            logger.info(f"Customer explicit confirmation recognized for session '{session_id}'. Creating reservation...")
            session.draft.confirmed_by_customer = True

            booking_result = tools_instance.create_reservation()

            if booking_result.get("status") == "confirmed":
                res_id = booking_result["reservation_id"]
                email_line = f"**Email:** {session.draft.customer_email}\n" if session.draft.customer_email else ""
                phone_line = f"**Contact Phone:** {session.draft.customer_phone}\n" if session.draft.customer_phone else ""
                special_line = f"**Special Requests:** {session.draft.special_requests}\n" if session.draft.special_requests else ""

                # Automatic Google Calendar Sync via unified MCP Client
                calendar_line = ""
                if session.google_calendar_authorized:
                    try:
                        cal_res = tools_instance.save_to_google_calendar()
                        if cal_res.get("success"):
                            mismatch = (
                                session.authorized_google_email
                                and session.draft.customer_email
                                and session.authorized_google_email.lower().strip() != session.draft.customer_email.lower().strip()
                            )
                            account_detail = f" (saved to connected Google account: `{session.authorized_google_email}`)" if mismatch else ""
                            calendar_line = f"📅 **Google Calendar:** Saved to your calendar{account_detail} with a reminder 3 hours (180 min) before!\n"
                        else:
                            calendar_line = f"📅 **Google Calendar:** Note: {cal_res.get('message', 'Could not sync with Google Calendar')}\n"
                    except Exception as cal_err:
                        logger.warning(f"Calendar sync exception: {cal_err}")
                        calendar_line = "📅 **Google Calendar:** Could not save calendar event at this time.\n"
                else:
                    render_url = os.getenv("RENDER_EXTERNAL_URL", "").strip()
                    fastapi_host = os.getenv("FASTAPI_HOST", "127.0.0.1").strip()
                    fastapi_port = os.getenv("FASTAPI_PORT", "8000")
                    if render_url:
                        base = render_url.rstrip("/")
                        auth_url = f"{base}/auth/google?session_id={session_id}"
                    elif "onrender.com" in fastapi_host or fastapi_host.startswith("http"):
                        base = fastapi_host if fastapi_host.startswith("http") else f"https://{fastapi_host}"
                        auth_url = f"{base.rstrip('/')}/auth/google?session_id={session_id}"
                    else:
                        auth_url = f"http://{fastapi_host}:{fastapi_port}/auth/google?session_id={session_id}"
                    calendar_line = (
                        f"💡 **Google Calendar Reminder:** [🔗 Connect Google Calendar]({auth_url}) "
                        f"to automatically sync your reservation with a 3-hour reminder.\n"
                    )

                confirmation_reply = (
                    f"Wonderful! Your reservation has been officially confirmed!\n\n"
                    f"**Reservation ID:** `{res_id}`\n"
                    f"**Guest Name:** {session.draft.customer_name}\n"
                    f"{email_line}"
                    f"**Date:** {session.draft.reservation_date}\n"
                    f"**Time:** {session.draft.reservation_time}\n"
                    f"**Party Size:** {session.draft.guest_count} guests\n"
                    f"{phone_line}"
                    f"{special_line}\n"
                    f"{calendar_line}\n"
                    f"We look forward to welcoming you to The Araaz Delights! Please let me know if you need anything else."
                )
                session.add_user_message(sanitized_text)
                session.add_model_message(confirmation_reply)
                logger.info(f"[PERF] session='{session_id}' path=CONFIRM_DETERMINISTIC guardrails={_t_guardrails:.1f}ms total={(_time.perf_counter() - _t_total_start)*1000:.1f}ms")
                return confirmation_reply, session.state.value, res_id
            else:
                fail_msg = booking_result.get("message") or booking_result.get("error") or "Unknown error"
                error_reply = (
                    f"I apologize, but we could not complete your reservation at this moment: {fail_msg}. "
                    f"Would you like to try another date or time?"
                )
                session.add_user_message(sanitized_text)
                session.add_model_message(error_reply)
                logger.info(f"[PERF] session='{session_id}' path=CONFIRM_FAILED guardrails={_t_guardrails:.1f}ms total={(_time.perf_counter() - _t_total_start)*1000:.1f}ms")
                return error_reply, session.state.value, None

        
        # 2.5. Deterministic past-date rejection BEFORE hitting Gemini
        past_date_match = re.search(
            r"\b(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\b",
            sanitized_text,
        )
        if past_date_match:
            candidate_date_str = past_date_match.group(1)
            date_valid, date_err = Guardrails.validate_reservation_date(candidate_date_str)
            if not date_valid and "past" in date_err.lower():
                past_date_reply = (
                    f"That date ({candidate_date_str}) is in the past. "
                    "Could you please provide today's date or a future date for your reservation?"
                )
                session.add_user_message(sanitized_text)
                session.add_model_message(past_date_reply)
                return past_date_reply, session.state.value, session.last_confirmed_reservation_id

        # 3. Topic relevance guardrail: Enforce reservation-only scope across all stages
        if Guardrails.is_off_topic(sanitized_text, session):
            logger.info(f"Off-topic message detected for session '{session_id}': '{sanitized_text[:50]}'")
            return (
                Guardrails.off_topic_response(),
                session.state.value,
                session.last_confirmed_reservation_id
            )

        clean = sanitized_text.strip()

        # Find the last message sent by the assistant to provide context
        last_bot_msg = ""
        for m in reversed(session.history):
            if m.get("role") == "model" and m.get("parts"):
                last_bot_msg = m["parts"][0].get("text", "").lower()
                break

        # 3.1 Check for incomplete email address submission (e.g. "zara987 is my email adress" or "zara987")
        incomplete_email = Guardrails.detect_incomplete_email(clean, last_bot_msg)
        if incomplete_email:
            guest_name_part = f", {session.draft.customer_name}" if session.draft.customer_name else ""
            incomplete_reply = (
                f"Thank you{guest_name_part}! It looks like that email address is incomplete (`{incomplete_email}`). "
                f"Could you please provide your full email address (including the '@' and domain, such as `{incomplete_email}@gmail.com`) "
                "so we can send your confirmation and reminder?"
            )
            session.add_user_message(sanitized_text)
            session.add_model_message(incomplete_reply)
            return incomplete_reply, session.state.value, session.last_confirmed_reservation_id

        # 4. Context-aware extraction of details directly from customer input
        # 4.1 Auto-extract email address if present in message
        email_match = re.search(r"\b([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})\b", clean)
        if email_match:
            raw_cand = email_match.group(1).lower()
            extracted_email = Guardrails.normalize_email(raw_cand)
            if not session.draft.customer_email:
                logger.info(f"Auto-extracted customer email '{extracted_email}' (normalized from '{raw_cand}') for session '{session_id}'")
                session.draft.customer_email = extracted_email
                if session.draft.has_required_booking_fields() and session.draft.hold_token:
                    session.set_state(ConversationState.AWAITING_CUSTOMER_CONFIRMATION)
            if not session.customer_profile or (session.customer_profile.get("email", "").lower() != extracted_email):
                try:
                    tools_instance = AgentTools(session)
                    tools_instance.get_customer_profile(email=extracted_email)
                except Exception as crm_err:
                    logger.warning(f"Could not auto-fetch CRM profile for email {extracted_email}: {crm_err}")

        # 4.2 Auto-extract customer name
        if not session.draft.customer_name:
            # Check for introductory phrases like "i am [Name]" or "my name is [Name]"
            name_intro = re.search(r"\b(?:my name is|i am|i'm)\s+([a-zA-Z]{2,25})\b", clean, re.IGNORECASE)
            if name_intro:
                cand = name_intro.group(1).strip()
                disqualified_intro = {
                    "a", "an", "the", "looking", "trying", "here", "ready", "interested",
                    "wondering", "asking", "calling", "fine", "good", "happy", "sorry",
                    "booking", "table"
                }
                if cand.lower() not in disqualified_intro:
                    session.draft.customer_name = cand.title()
                    logger.info(f"Auto-extracted customer name '{cand.title()}' from introduction for session '{session_id}'")
                    if session.draft.has_required_booking_fields() and session.draft.hold_token:
                        session.set_state(ConversationState.AWAITING_CUSTOMER_CONFIRMATION)

            elif session.state in (
                ConversationState.SLOT_AVAILABLE,
                ConversationState.COLLECTING_DETAILS,
            ):
                name_match = re.match(
                    r"^(?:this is|it's|name is)?\s*([a-zA-Z][a-zA-Z\s.'-]{1,40})$",
                    clean,
                    re.IGNORECASE,
                )
                if name_match:
                    candidate_name = name_match.group(1).strip()
                    disqualified = {
                        "hello", "hi", "hey", "hii", "namaste", "bye", "goodbye",
                        "yes", "yeah", "yep", "no", "nope", "okay", "ok", "sure",
                        "table", "reservation", "booking", "tomorrow", "today", "tonight",
                        "thanks", "thank you", "alright", "fine"
                    }
                    words = candidate_name.lower().split()
                    if not any(w in disqualified for w in words) and len(words) <= 4:
                        last_bot_msg = ""
                        for m in reversed(session.history):
                            if m.get("role") == "model":
                                last_bot_msg = m["parts"][0]["text"].lower()
                                break
                        if "name" in last_bot_msg or session.state == ConversationState.SLOT_AVAILABLE:
                            logger.info(f"Auto-extracted customer name '{candidate_name.title()}' for session '{session_id}'")
                            session.draft.customer_name = candidate_name.title()
                            if session.draft.has_required_booking_fields() and session.draft.hold_token:
                                session.set_state(ConversationState.AWAITING_CUSTOMER_CONFIRMATION)

        # 5. Update Session History with user message
        session.add_user_message(sanitized_text)

        # 6. Check for API key configuration
        client = self._get_genai_client()
        if not client:
            fallback_reply = (
                "⚠️ **Gemini API Key Missing**: Please set your valid `GEMINI_API_KEY` in the `.env` file to enable the AI agent. "
                "Get your key at https://aistudio.google.com/"
            )
            session.add_model_message(fallback_reply)
            return fallback_reply, session.state.value, session.last_confirmed_reservation_id

        # 7. Bind Tools to this specific session
        tools_instance = AgentTools(session)

        # Synchronous wrapper functions for Gemini tool calling
        def update_reservation_details(
            name: str = "",
            phone: str = "",
            email: str = "",
            date: str = "",
            time: str = "",
            guest_count: int = 0,
            special_requests: str = "",
            confirmed_by_customer: bool = False,
            seating_preference: str = "",
            dietary_preferences: str = "",
        ) -> Dict[str, Any]:
            """Record customer details, seating preferences, or explicit confirmation extracted from conversation."""
            return tools_instance.update_reservation_details(
                name=name or None,
                phone=phone or None,
                email=email or None,
                date=date or None,
                time=time or None,
                guest_count=guest_count if guest_count > 0 else None,
                special_requests=special_requests or None,
                confirmed_by_customer=confirmed_by_customer if confirmed_by_customer else None,
                seating_preference=seating_preference or None,
                dietary_preferences=dietary_preferences or None,
            )

        def check_table_availability(
            reservation_date: str,
            reservation_time: str,
            guest_count: int,
        ) -> Dict[str, Any]:
            """Check table availability through the Araaz Delights MCP server."""
            return tools_instance.check_table_availability(
                reservation_date=reservation_date,
                reservation_time=reservation_time,
                guest_count=guest_count,
            )
           
            
        def find_alternative_slots(
            reservation_date: str,
            requested_time: str,
            guest_count: int,
        ) -> Dict[str, Any]:
            """Find alternative available time slots when requested time is booked."""
            return tools_instance.find_alternative_slots(
                reservation_date=reservation_date,
                requested_time=requested_time,
                guest_count=guest_count,
            )

        def create_reservation(
            customer_name: str = "",
            customer_phone: str = "",
            special_requests: str = "",
        ) -> Dict[str, Any]:
            """Book and confirm table reservation after customer has explicitly agreed."""
            return tools_instance.create_reservation(
                customer_name=customer_name or None,
                customer_phone=customer_phone or None,
                special_requests=special_requests or None,
            )

        def get_reservation_details(reservation_id: str) -> Dict[str, Any]:
            """Lookup an existing reservation by its reservation code."""
            return tools_instance.get_reservation_details(reservation_id)

        def cancel_existing_reservation(reservation_id: str) -> Dict[str, Any]:
            """Cancel an active reservation by its reservation code."""
            return tools_instance.cancel_existing_reservation(reservation_id)

        def update_confirmed_reservation(
            reservation_id: str,
            reservation_date: str = "",
            reservation_time: str = "",
            guest_count: int = 0,
            seating_preference: str = "",
            special_requests: str = "",
        ) -> Dict[str, Any]:
            """Update an existing confirmed reservation's date, time, party size, or seating."""
            return tools_instance.update_confirmed_reservation(
                reservation_id=reservation_id,
                reservation_date=reservation_date or None,
                reservation_time=reservation_time or None,
                guest_count=guest_count if guest_count > 0 else None,
                seating_preference=seating_preference or None,
                special_requests=special_requests or None,
            )

        def save_to_google_calendar() -> Dict[str, Any]:
            """Save the current confirmed reservation to the customer's authorized Google Calendar with a 3-hour reminder."""
            return tools_instance.save_to_google_calendar()

        def get_customer_profile(email: str = "", phone: str = "") -> Dict[str, Any]:
            """Lookup customer loyalty profile, VIP tier, visit history, and preferences by email or phone."""
            return tools_instance.get_customer_profile(email=email or None, phone=phone or None)

        def update_customer_preferences(
            dietary_preferences: str = "",
            seating_preference: str = "",
            notes: str = "",
        ) -> Dict[str, Any]:
            """Update customer's dietary restrictions, seating preferences, or notes in the CRM system."""
            return tools_instance.update_customer_preferences(
                dietary_preferences=dietary_preferences or None,
                seating_preference=seating_preference or None,
                notes=notes or None,
            )

        # 5. Build Dynamic System Prompt with current runtime state
        _t_prompt_start = _time.perf_counter()
        system_instruction = build_system_prompt(session)
        _t_prompt_ms = (_time.perf_counter() - _t_prompt_start) * 1000

        # 6. Execute Gemini Generation with Tool Calling Loop
        try:
            available_tools = [
                update_reservation_details,
                check_table_availability,
                find_alternative_slots,
                create_reservation,
                get_reservation_details,
                cancel_existing_reservation,
                update_confirmed_reservation,
                save_to_google_calendar,
                get_customer_profile,
                update_customer_preferences,
            ]

            # Build message history for Gemini SDK
            contents = []
            for msg in session.history:
                role = msg.get("role", "user")
                text = msg["parts"][0]["text"]
                contents.append(
                    types.Content(
                        role=role,
                        parts=[types.Part.from_text(text=text)]
                    )
                )

            config = types.GenerateContentConfig(
                system_instruction=system_instruction,
                tools=available_tools,
                temperature=0.2,
                max_output_tokens=600,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(
                    disable=False,
                    maximum_remote_calls=5,
                ),
            )

            # Candidate models for high availability and load resilience
            candidate_models = [self.model]
            for m in ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite"):
                if m not in candidate_models:
                    candidate_models.append(m)

            response = None
            last_exc = None
            _t_gemini_start = _time.perf_counter()
            _gemini_model_used = None

            for model_name in candidate_models:
                for attempt in range(2):
                    try:
                        response = client.models.generate_content(
                            model=model_name,
                            contents=contents,
                            config=config,
                        )
                        if response:
                            _gemini_model_used = model_name
                            break
                    except Exception as err:
                        last_exc = err
                        err_str = str(err)
                        # Check for transient server spikes (503 UNAVAILABLE / 429 Resource Exhausted)
                        if any(marker in err_str for marker in ("503", "429", "UNAVAILABLE", "high demand")):
                            logger.warning(
                                f"Transient demand spike on model '{model_name}' (attempt {attempt+1}/2): {err}. "
                                f"Waiting 1.0s before retrying..."
                            )
                            await asyncio.sleep(1.0)
                            continue
                        logger.warning(f"Model '{model_name}' attempt failed: {err}. Trying next candidate...")
                        break
                if response:
                    break

            _t_gemini_ms = (_time.perf_counter() - _t_gemini_start) * 1000

            if not response:
                raise last_exc or RuntimeError("All Gemini model candidates failed to respond.")

            raw_reply = response.text or "I have processed your request. How else may I assist you?"

            # Ensure returning guest recognition greeting is present if returning customer was recognized
            if session.is_returning_customer and not session.returning_guest_greeted and session.customer_profile:
                past_visits = session.customer_profile.get("total_visits", 1)
                upcoming_visit = past_visits + 1
                suffix = "th" if 11 <= (upcoming_visit % 100) <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(upcoming_visit % 10, "th")
                visit_str = f"{upcoming_visit}{suffix}"
                guest_name = session.draft.customer_name or session.customer_profile.get("name") or "valued guest"

                has_welcome = "welcome back" in raw_reply.lower()
                has_visit = f"{visit_str} visit" in raw_reply.lower() or f"{upcoming_visit}" in raw_reply.lower()

                if not (has_welcome and has_visit):
                    welcome_prefix = f"Welcome back, {guest_name}! Wonderful to have you back at The Araaz Delights for your {visit_str} visit.\n\n"
                    if has_welcome:
                        raw_reply = re.sub(r"(?i)welcome back[^.!?\n]*[.!?]?\s*", "", raw_reply)
                    raw_reply = welcome_prefix + raw_reply.strip()
                session.returning_guest_greeted = True

            # 7. Apply Output Guardrails
            sanitized_reply = Guardrails.sanitize_output(raw_reply)

            # 8. Record model reply in session history
            session.add_model_message(sanitized_reply)

            _t_total_ms = (_time.perf_counter() - _t_total_start) * 1000
            logger.info(
                f"[PERF] session='{session_id}' path=GEMINI "
                f"model={_gemini_model_used} "
                f"guardrails={_t_guardrails:.1f}ms "
                f"prompt={_t_prompt_ms:.1f}ms "
                f"gemini={_t_gemini_ms:.1f}ms "
                f"history_msgs={len(contents)} "
                f"total={_t_total_ms:.1f}ms"
            )

            return (
                sanitized_reply,
                session.state.value,
                session.last_confirmed_reservation_id,
            )

        except Exception as exc:
            _t_total_ms = (_time.perf_counter() - _t_total_start) * 1000
            logger.error(f"Error during Gemini processing: {exc} [total={_t_total_ms:.1f}ms]", exc_info=True)
            fallback = "I apologize, but I encountered a temporary issue processing your request. Could you please rephrase or try again?"
            session.add_model_message(fallback)
            return fallback, session.state.value, session.last_confirmed_reservation_id


# Global singleton instance of chatbot agent
chatbot_agent = RestaurantChatbotAgent()
