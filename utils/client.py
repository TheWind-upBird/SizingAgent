import os

from .json_response import parse_json_response

DEFAULT_MODELS = {
    "openrouter": "google/gemini-2.5-flash",
    "bedrock": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
}


class ModelError(RuntimeError):
    pass


class ModelClient:
    def __init__(self, provider, model=None):
        self.provider = provider
        self.model = model or DEFAULT_MODELS[provider]
        self.calls = 0
        if provider == "bedrock":
            import boto3

            region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION", "us-east-1")
            self.runtime = boto3.client("bedrock-runtime", region_name=region)
        else:
            import requests

            key = os.environ.get("OPENROUTER_API_KEY")
            if not key:
                raise ModelError("Set OPENROUTER_API_KEY to use OpenRouter.")
            self.session = requests.Session()
            self.session.headers["Authorization"] = f"Bearer {key}"

    def generate(self, prompt, *, system, temperature, json_mode=True):
        self.calls += 1
        try:
            if self.provider == "bedrock":
                response = self.runtime.converse(
                    modelId=self.model,
                    system=[{"text": system}],
                    messages=[{"role": "user", "content": [{"text": prompt}]}],
                    inferenceConfig={"temperature": temperature, "maxTokens": 8192},
                )
                text = "".join(
                    block.get("text", "") for block in response["output"]["message"]["content"]
                )
            else:
                response = self.session.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    json={
                        "model": self.model,
                        "temperature": temperature,
                        "max_tokens": 8192,
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": prompt},
                        ],
                    },
                    timeout=(10, 180),
                )
                response.raise_for_status()
                text = response.json()["choices"][0]["message"]["content"]
            if not text:
                raise ValueError("Empty response")
        except Exception as exc:
            raise ModelError(f"{self.provider} request failed for {self.model}: {exc}") from exc
        return parse_json_response(text) if json_mode else text
