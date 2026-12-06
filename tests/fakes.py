"""A scripted stand-in for the LLM so the whole pipeline can be tested offline."""
from backend.app.core.llm import LLMResponse, ToolCall


class FakeLLM:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def chat(self, messages, tools=None, tool_choice=None, temperature=0.2, max_tokens=700):
        self.calls.append({"messages": messages, "tools": tools})
        if not self.script:
            raise AssertionError("FakeLLM ran out of scripted responses")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def route(agent, reply=None):
    args = {"agent": agent, "reason": "test"}
    if reply:
        args["reply"] = reply
    return LLMResponse(content="", tool_calls=[ToolCall("r1", "delegate", args)], tokens_in=50, tokens_out=10, latency_ms=5, model="fake")


def call(name, **args):
    return LLMResponse(content="", tool_calls=[ToolCall(f"c-{name}", name, args)], tokens_in=100, tokens_out=20, latency_ms=8, model="fake")


def say(text):
    return LLMResponse(content=text, tokens_in=100, tokens_out=30, latency_ms=8, model="fake")
