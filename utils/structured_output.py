import math


def finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def generate_structured(
    client, prompt, *, system, temperature, validate, diagnostics, on_call=None
):

    for attempt in range(2):
        diagnostics["llm_calls"] = diagnostics.get("llm_calls", 0) + 1
        if on_call:
            on_call()
        response = client.generate(prompt, system=system, json_mode=True, temperature=temperature)
        if isinstance(response, dict) and "error" in response:
            reason = response["error"]
            if reason != "parse_failed":
                diagnostics.setdefault("output_errors", []).append(
                    {"attempt": attempt, "reason": str(reason), "retry": False}
                )
                return None
        else:
            reason = validate(response)
        if reason is None:
            return response
        diagnostics.setdefault("output_errors", []).append(
            {"attempt": attempt, "reason": str(reason), "retry": attempt == 0}
        )
        if attempt == 0:
            prompt += (
                "\n\nThe previous response failed the output contract: "
                + str(reason)
                + ". Regenerate one complete JSON object from the same measured state. "
                "Use evaluated finite numbers in numeric fields; put equations only in strings. "
                "Keep each explanation to one short sentence and finish all required fields."
            )
    return None
