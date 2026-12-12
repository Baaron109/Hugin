import random
import re
from datetime import datetime


class DialogueEngine:
    """
    Generates personality-aware, mood-modulated dialogue, natural command wrappers,
    contextual follow-ups, small talk, conversation callbacks, and configurable idle chatter.
    """

    MOODS = ("Curious", "Pleased", "Focused", "Quiet", "Calm")

    # Event-driven mood triggers, checked in order: (mood, intents, command must have succeeded)
    _MOOD_TRIGGERS = (
        ("Curious", ("wikipedia", "fact", "riddle", "chat_smalltalk", "dictionary", "translation"), False),
        ("Pleased", ("chat_ack", "joke", "name_update", "preferences_update", "memory_remember_fact"), True),
        (
            "Focused",
            (
                "calculator", "file_search", "folder_search", "folder_organize", "app_launch",
                "file_summary", "duplicate_search", "productivity", "conversion",
            ),
            False,
        ),
    )

    # Greetings keyed on a time-of-day word in the user's message, checked in order
    _TIME_GREETINGS = (
        ("morning", (
            "Good morning{who}! Ready for the day?",
            "Morning{who}! Hope you slept well.",
            "Good morning{who}. Would you like your daily briefing or just a quiet chat?",
        )),
        ("afternoon", (
            "Good afternoon{who}! How is your day treating you?",
            "Afternoon{who}! What's on your mind?",
        )),
        ("evening", (
            "Good evening{who}! Winding down for the day?",
            "Evening{who}! How did today go?",
        )),
    )

    def __init__(self, memory_manager):
        self.mem = memory_manager
        # intent -> handler(intent, raw_result, user_message, mood), used by wrap_command_response
        self._command_wrappers = {
            "app_launch": self._wrap_app_launch,
            "productivity": self._wrap_productivity,
            "calculator": self._wrap_calculator,
            "weather": self._wrap_weather,
            "wikipedia": self._wrap_wikipedia,
            "books": self._wrap_books_or_music,
            "music": self._wrap_books_or_music,
            "joke": self._wrap_joke_or_fact,
            "fact": self._wrap_joke_or_fact,
        }

    # ------------------------------------------------------------
    # MOOD MANAGEMENT
    # ------------------------------------------------------------

    @property
    def current_mood(self) -> str:
        return self.mem.state.get("mood", "Calm")

    def shift_mood(self, target_mood: str, delta: int = 1) -> None:
        if target_mood not in self.MOODS:
            return
        with self.mem.lock:
            state = self.mem.state
            if state["mood"] == target_mood:
                state["mood_intensity"] = min(3, state.get("mood_intensity", 1) + delta)
            else:
                state["mood"] = target_mood
                state["mood_intensity"] = max(1, delta)
            state["turns_since_mood_shift"] = 0
            self.mem.save_state()

    def update_mood_after_turn(self, intent: str | None, user_msg: str, command_succeeded: bool = True) -> None:
        text = user_msg.casefold()
        with self.mem.lock:
            baseline = self.mem.state["personality"].get("baseline_mood", "Calm")

            # Event-driven mood shifts
            event_mood = self._event_mood(intent, text, command_succeeded)
            if event_mood:
                self.shift_mood(event_mood, 1)
                return

            # Gradual decay back toward baseline (Calm)
            self._decay_toward_baseline(baseline)
            self.mem.save_state()

    def _event_mood(self, intent: str | None, text: str, command_succeeded: bool) -> str | None:
        """Mood this turn should shift to, or None when the turn is neutral."""
        for mood, intents, needs_success in self._MOOD_TRIGGERS:
            if intent in intents and (command_succeeded or not needs_success):
                return mood
        if intent in (None, "chat_ack") and len(text.split()) <= 2:
            return "Quiet"
        return None

    def _decay_toward_baseline(self, baseline: str) -> None:
        state = self.mem.state
        turns = int(state.get("turns_since_mood_shift", 0)) + 1
        state["turns_since_mood_shift"] = turns
        if state["mood"] == baseline or turns < 3:
            return
        intensity = int(state.get("mood_intensity", 1)) - 1
        if intensity <= 0:
            state["mood"] = baseline
            state["mood_intensity"] = 0
            state["turns_since_mood_shift"] = 0
        else:
            state["mood_intensity"] = intensity

    # ------------------------------------------------------------
    # PERSONALITY & ADDRESSING HELPERS
    # ------------------------------------------------------------

    def _get_address(self, formal: bool = False) -> str:
        prof = self.mem.memory["user_profile"]
        name = prof.get("preferred_name", "").strip()
        hon = prof.get("honorific", "").strip()
        if formal and hon:
            return hon.capitalize()
        if name and hon:
            return hon.capitalize() if random.random() < 0.25 else name
        return name or (hon.capitalize() if hon else "")

    def _maybe_quirk(self) -> str:
        """Occasionally add a subtle personality expression (~15% chance, suppressed in Quiet/Focused)."""
        if self.current_mood in ("Quiet", "Focused") or random.random() > 0.15:
            return ""
        quirks = self.mem.state["personality"].get("quirks", [])
        if not quirks:
            return ""
        return f" *{random.choice(quirks)}*"

    def _is_favourite_topic(self, topic: str | None, text: str = "") -> bool:
        if not topic and not text:
            return False
        favs = [f.casefold() for f in self.mem.state["personality"].get("favourite_subjects", [])]
        combined = f"{topic or ''} {text}".casefold()
        return any(fav in combined for fav in favs)

    def _apply_mood_tone(self, base_text: str) -> str:
        mood = self.current_mood
        if mood == "Quiet":
            # Keep responses concise: trim trailing optional chatter if multi-sentence
            sentences = re.split(r"(?<=[.!?])\s+", base_text.strip())
            return sentences[0] if sentences else base_text
        if mood == "Focused":
            return base_text
        if mood == "Curious":
            suffixes = ["", " Tell me more if you'd like!", " Always fun to explore."]
            return base_text + random.choice(suffixes)
        if mood == "Pleased":
            return base_text + self._maybe_quirk()
        return base_text + self._maybe_quirk()

    # ------------------------------------------------------------
    # CONVERSATIONAL HANDLERS
    # ------------------------------------------------------------

    def handle_greeting(self, message: str) -> str:
        text = message.casefold()
        addr = self._get_address()
        who = f", {addr}" if addr else ""
        gap = self.mem.get_seconds_since_last_interaction()

        # Returning after a long absence (> 4 hours)
        if gap is not None and gap > 14400:
            return self._greet_returning(who)

        options = self._time_greeting_options(text, who) or self._mood_greeting_options(who)
        return random.choice(options) + self._maybe_quirk()

    def _greet_returning(self, who: str) -> str:
        callback = self.mem.get_callback_candidate()
        returning = [
            f"Welcome back{who}! It's been a little while.",
            f"Good to see you again{who}! I was just resting quietly.",
            f"Hey there{who} — nice to have you back."
        ]
        reply = random.choice(returning)
        if callback and self.current_mood != "Quiet":
            reply += f" Earlier we touched on {callback['label']} — how have things been since?"
        return reply

    def _time_greeting_options(self, text: str, who: str) -> list[str]:
        """Greetings for a time-of-day word in the message (empty if there is none)."""
        for keyword, templates in self._TIME_GREETINGS:
            if keyword in text:
                return [template.format(who=who) for template in templates]
        return []

    def _mood_greeting_options(self, who: str) -> list[str]:
        hour = datetime.now().hour
        time_hint = "morning" if hour < 12 else ("afternoon" if hour < 18 else "evening")
        by_mood = {
            "Quiet": [f"Hey{who}.", f"Hi{who}."],
            "Focused": [f"Hello{who}. What can I help you with?", f"Hey{who} — ready when you are."],
            "Curious": [f"Hey{who}! What are we exploring today?", f"Hello{who}! Have you come across anything interesting today?"],
            "Pleased": [f"Hey{who}! Great to hear from you.", f"Hello{who}! Always happy to chat."],
            "Calm": [f"Hello{who}! Good {time_hint}.", f"Hey there{who}! How's it going?", f"Hi{who}! What's on your mind?"]
        }
        return by_mood.get(self.current_mood, by_mood["Calm"])

    def handle_goodbye(self) -> str:
        addr = self._get_address()
        who = f", {addr}" if addr else ""
        by_mood = {
            "Quiet": [f"Bye{who}.", f"Take care{who}."],
            "Focused": [f"Understood. Talk later{who}.", f"Signing off for now{who}."],
            "Curious": [f"See you soon{who}! Let me know what you discover next.", f"Goodbye{who}! Come back whenever you want to chat."],
            "Pleased": [f"Take care{who}! I enjoyed our chat.", f"Goodbye{who}! Have a wonderful rest of your day."],
            "Calm": [f"See you later{who}!", f"Take care{who}, I'll be right here when you need me.", f"Goodbye{who}!"]
        }
        return random.choice(by_mood.get(self.current_mood, by_mood["Calm"]))

    def handle_acknowledgement(self, message: str, context: dict) -> str:
        text = message.casefold()
        topic = context.get("current_topic")

        if any(w in text for w in ("thank", "thx", "ty", "cheers")):
            options = [
                "You're very welcome!",
                "Happy to help anytime.",
                "No problem at all!",
                "Glad I could help."
            ]
            if self.current_mood == "Quiet":
                return "You're welcome."
            reply = random.choice(options)
            if topic == "weather":
                reply += " Let me know if you want to check the rest of the week."
            elif topic in ("books", "music"):
                reply += " Ask anytime if you'd like another recommendation."
            return reply

        if "interesting" in text:
            self.shift_mood("Curious", 1)
            options = [
                "Right? It really makes you think.",
                "I thought so too! Want to dig a little deeper into it?",
                "It's fascinating how much there is to uncover about that."
            ]
            return random.choice(options)

        # Generic "okay", "I see", "alright", "cool"
        if self.current_mood == "Quiet":
            return random.choice(["Got it.", "Alright.", "Mm."])
        options = [
            "Alright! What would you like to do next?",
            "Fair enough. Just let me know if anything else comes to mind.",
            "Got it. I'm here whenever you're ready."
        ]
        return random.choice(options)

    def handle_smalltalk(self, message: str) -> str:
        text = message.casefold()
        self.mem.record_topic_mention("smalltalk")

        if "bored" in text:
            options = [
                "Boredom is a tough spot! Want a quick riddle, a weird random fact, or a terrible joke to break it up?",
                "If you're bored, we could try a brain teaser, look up something bizarre, or find some new music. What sounds best?",
                "I know that feeling. Say the word and I can throw a riddle or some trivia your way."
            ]
            return random.choice(options)

        if any(w in text for w in ("hobby", "hobbies", "like to do", "enjoy", "favourite subject", "favorite subject", "about yourself")):
            favs = self.mem.state["personality"].get("favourite_subjects", ["astronomy", "music"])
            return (
                f"I have a soft spot for {', '.join(favs[:3])}, plus keeping messy folders tidy when you let me. "
                "What kind of hobbies have been keeping you busy lately?"
            )

        if any(w in text for w in ("what are you doing", "what's up", "how is your day")):
            mood_lines = {
                "Curious": "Just wondering about random facts and waiting for an interesting question! What's up with you?",
                "Focused": "Keeping an eye on things and ready to help with whatever tasks you have lined up.",
                "Quiet": "Just resting quietly here. How's your day?",
                "Pleased": "Having a pretty good day! Just enjoying the company. How are things on your end?",
                "Calm": "Just relaxing on your desktop and keeping things running smoothly. How's your day going?"
            }
            return mood_lines.get(self.current_mood, mood_lines["Calm"])

        return "I'm always up for a bit of small talk — music, weather, hobbies, you name it. What's on your mind?"

    def handle_followup_reply(self, message: str, context: dict) -> str:
        topic = context.get("current_topic")
        # Save meaningful user thoughts as a potential callback
        self.mem.record_topic_mention(topic or "conversation", snippet=message)

        if self.current_mood == "Quiet":
            return "I see. Thanks for sharing."

        responses = [
            "That makes a lot of sense. What got you into that in the first place?",
            "I like hearing your take on that. Do you spend much time on it?",
            "Fair enough! It's always interesting to see how different people look at things."
        ]
        return random.choice(responses) + self._maybe_quirk()

    def handle_mood_query(self) -> str:
        mood = self.current_mood
        descriptions = {
            "Curious": "I'm feeling pretty Curious right now — eager to learn or solve something!",
            "Pleased": "I'm feeling Pleased! Our conversation has been really enjoyable.",
            "Focused": "I'm in a Focused mood — ready to tackle tasks cleanly and directly.",
            "Quiet": "I'm feeling a bit Quiet at the moment, so I'm keeping things brief.",
            "Calm": "I'm feeling Calm and relaxed right now."
        }
        return descriptions.get(mood, f"I'm feeling {mood}.")

    def handle_fallback(self, message: str, rivescript_reply: str | None, context: dict) -> str:
        """
        Clean up RiveScript fallback so we avoid repetitive robotic 'I don't understand' replies,
        offering natural clarification or conversational continuity instead.
        """
        generic_markers = (
            "err: no reply matched",
            "i don't understand",
            "i do not understand",
            "i'm not sure i understand",
            "can you rephrase"
        )
        is_generic = (
            not rivescript_reply
            or any(marker in rivescript_reply.casefold() for marker in generic_markers)
        )

        if not is_generic:
            return self._apply_mood_tone(rivescript_reply)

        if self.current_mood == "Quiet":
            return "Could you clarify what you mean?"

        topic = context.get("current_topic")
        if topic and topic not in ("smalltalk", "identity", "memory"):
            return (
                f"I'm not quite sure how to respond to that — are we still talking about {topic}, "
                "or did you want me to run a specific command?"
            )

        options = [
            "I'm not quite sure I caught what you meant there — could you rephrase that for me?",
            "Hmm, I missed the thread on that one. Are you asking me to do something specific, or just chatting?",
            "I'm a little unsure what you're aiming for there. Tell me a bit more so I can follow along!"
        ]
        return random.choice(options)

    # ------------------------------------------------------------
    # NATURAL COMMAND WRAPPERS & CONTEXTUAL FOLLOW-UPS
    # ------------------------------------------------------------

    def wrap_command_response(self, intent: str, raw_result: str, user_message: str) -> str:
        """
        Enriches functional command results with natural conversational framing,
        enthusiasm for favourite subjects, and relevant follow-up prompts.
        """
        if not raw_result:
            return raw_result

        mood = self.current_mood
        wrapper = self._command_wrappers.get(intent)
        if wrapper is None:
            return raw_result
        return wrapper(intent, raw_result, user_message, mood)

    def _wrap_app_launch(self, intent: str, raw_result: str, user_message: str, mood: str) -> str:
        """App / file launching natural phrasing."""
        if raw_result.startswith("Opening "):
            target = raw_result[len("Opening "):].rstrip("!")
            if mood == "Quiet":
                return f"Opening {target}."
            if mood == "Focused":
                return f"Launching {target} now."
            openers = [
                f"Alright, I'll open {target} for you.",
                f"Sure thing — launching {target} now.",
                f"On it! Opening {target} for you."
            ]
            return random.choice(openers)
        if raw_result.startswith("I couldn't find"):
            return (
                f"{raw_result} Make sure the app is installed or try giving me the exact folder or file path."
            )
        return raw_result

    def _wrap_productivity(self, intent: str, raw_result: str, user_message: str, mood: str) -> str:
        """Reminders, timers, lists and notes: short confirmations get a light touch."""
        confirmations = ("Okay,", "Timer set", "Alarm set", "Added", "Noted", "Checked off", "Pomodoro started")
        if mood in ("Quiet", "Focused") or "\n" in raw_result or not raw_result.startswith(confirmations):
            return raw_result
        return random.choice(("", "", "Got it! ", "Done! ", "Sure thing. ")) + raw_result

    def _wrap_calculator(self, intent: str, raw_result: str, user_message: str, mood: str) -> str:
        """Calculator natural phrasing."""
        if raw_result.startswith("I couldn't calculate"):
            return "I couldn't quite parse that math expression. Try something like 'calculate 24 * 7' or '120 divided by 4'."
        if mood == "Quiet":
            return f"It's {raw_result}."
        if mood == "Focused":
            return f"Result: {raw_result}."
        phrasings = [
            f"That works out to {raw_result}.",
            f"The answer is {raw_result}.",
            f"Let's see — that equals {raw_result}."
        ]
        return random.choice(phrasings)

    def _wrap_weather(self, intent: str, raw_result: str, user_message: str, mood: str) -> str:
        """Weather natural framing + contextual follow-up."""
        if raw_result.startswith(("Please tell me", "I couldn't", "I can only")):
            return raw_result
        if mood in ("Curious", "Calm", "Pleased") and "7-day forecast" not in raw_result:
            followups = [
                " Would you like to see the forecast for the rest of the week?",
                " Planning to head outside today?",
                ""
            ]
            return raw_result + random.choice(followups)
        return raw_result

    def _wrap_wikipedia(self, intent: str, raw_result: str, user_message: str, mood: str) -> str:
        """Wikipedia enthusiasm + follow-up."""
        if raw_result.startswith(("What topic", "I couldn't")):
            return raw_result
        self.mem.record_topic_mention(user_message, snippet=user_message)
        enthusiasm = ""
        if self._is_favourite_topic(None, user_message) and mood != "Quiet":
            enthusiasm = "Oh, I actually love this topic! "
        followup = ""
        if mood == "Curious":
            followup = "\n\nWould you like to explore a related concept next?"
        return enthusiasm + raw_result + followup

    def _wrap_books_or_music(self, intent: str, raw_result: str, user_message: str, mood: str) -> str:
        """Books / Music natural enthusiasm + follow-up."""
        if raw_result.startswith("I couldn't"):
            return raw_result
        enthusiasm = "Music is one of my favourite topics! " if (intent == "music" and mood != "Quiet") else ""
        followup = " Let me know if you want another suggestion or a different genre." if mood != "Quiet" else ""
        return enthusiasm + raw_result + followup

    def _wrap_joke_or_fact(self, intent: str, raw_result: str, user_message: str, mood: str) -> str:
        """Joke / Fact natural follow-up."""
        if raw_result.startswith("I couldn't"):
            return raw_result
        if mood == "Curious" and intent == "fact":
            return raw_result + " Want another one?"
        if mood == "Pleased" and intent == "joke":
            return raw_result + " Have another one in mind if you want!"
        return raw_result

    # ------------------------------------------------------------
    # CONFIGURABLE IDLE DIALOGUE
    # ------------------------------------------------------------

    def get_idle_dialogue(self) -> str | None:
        """
        Returns an occasional idle remark if idle dialogue is enabled and
        enough time has elapsed since both the last user message and the last idle remark.
        """
        with self.mem.lock:
            cfg = self.mem.state.get("idle_config", {})
            if not cfg.get("enabled", True):
                return None

            idle_after = int(cfg.get("idle_after_seconds", 300))
            min_interval = int(cfg.get("min_interval_seconds", 600))

            since_user = self.mem.get_seconds_since_last_interaction()
            if since_user is None or since_user < idle_after:
                return None

            from memory_manager import _parse_iso, _now_iso
            last_idle = _parse_iso(self.mem.state["interaction_stats"].get("last_idle_at", ""))
            if last_idle is not None:
                since_idle = (datetime.now().astimezone() - last_idle).total_seconds()
                if since_idle < min_interval:
                    return None

            self.mem.state["interaction_stats"]["last_idle_at"] = _now_iso()
            self.mem.save_state()

        addr = self._get_address()
        who = f", {addr}" if addr else ""
        callback = self.mem.get_callback_candidate()

        lines = [
            f"Just checking in quietly{who} — let me know if you need anything.",
            "It's peaceful here on the desktop. Feel free to ask for a riddle or some music anytime.",
            "I was just thinking about a random trivia fact... let me know if you're taking a break!"
        ]
        if callback:
            lines.append(f"Random thought{who}: I still remember us talking about {callback['label']} earlier.")
        return random.choice(lines)