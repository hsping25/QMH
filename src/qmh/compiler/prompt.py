"""Cheap prompt eligibility check for the no-op hook path."""


def should_compile(prompt):
    return (isinstance(prompt, str) and len(prompt) <= 64_000 and sum(not ch.isspace() for ch in prompt) >= 12
            and not prompt.lstrip().lower().startswith(("/loop", "<subagent", "<task-notification", "<system-reminder")))
