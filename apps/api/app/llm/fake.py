"""A fake provider for tests and offline development.

It returns scripted answers (or raises scripted errors) in order, and records
every call so tests can check what was sent. No network, no cost.
"""

from collections.abc import Iterator, Sequence

from app.llm.types import Completion, Message, Usage

Script = str | Exception


class FakeProvider:
    name = "fake"

    def __init__(self, responses: Sequence[Script], model: str = "fake-model") -> None:
        if not responses:
            raise ValueError("FakeProvider needs at least one scripted response")
        self.model = model
        self._responses = list(responses)
        self.calls: list[list[Message]] = []

    def _next(self) -> str:
        # The last response repeats forever, so short scripts are easy to write.
        item = self._responses.pop(0) if len(self._responses) > 1 else self._responses[0]
        if isinstance(item, Exception):
            raise item
        return item

    def complete(self, messages: Sequence[Message], max_tokens: int = 1024) -> Completion:
        self.calls.append(list(messages))
        text = self._next()
        usage = Usage(
            input_tokens=sum(len(m.content.split()) for m in messages),
            output_tokens=len(text.split()),
        )
        return Completion(
            text=text,
            provider=self.name,
            model=self.model,
            usage=usage,
            stop_reason="end_turn",
        )

    def stream(self, messages: Sequence[Message], max_tokens: int = 1024) -> Iterator[str]:
        self.calls.append(list(messages))
        text = self._next()
        for i, word in enumerate(text.split(" ")):
            yield word if i == 0 else " " + word
