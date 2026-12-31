import json
import re


def parse_json_response(text):
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)

    starts = [i for i in (cleaned.find("{"), cleaned.find("[")) if i >= 0]
    if starts:
        try:
            value, _ = json.JSONDecoder(strict=False).raw_decode(cleaned[min(starts) :])
            return value
        except (json.JSONDecodeError, ValueError):
            pass

    return {"error": "parse_failed", "raw": text}
