import threading
from contextlib import contextmanager
from typing import Any

from app.alerts.summary.service import SummaryRuntime
from app.alerts.summary.writer import SummaryDraft
from app.llm.structured import StructuredReply, Usage


class FakeSummaryWriter:
    """A writer whose answers are scripted per call: a line, an Exception, or an Event to wait
    for before the next entry answers. A callable is called with the card input."""

    def __init__(self, *answers: Any, model: str = "fake/model") -> None:
        self.answers = list(answers)
        self.model = model
        self.calls: list[Any] = []
        self.threads: list[threading.Thread] = []
        self._lock = threading.Lock()

    def run(self, item) -> StructuredReply[SummaryDraft]:
        with self._lock:
            self.calls.append(item)
            self.threads.append(threading.current_thread())
            answer = self.answers.pop(0) if self.answers else ""
        if isinstance(answer, threading.Event):
            answer.wait(5)
            answer = ""
        if callable(answer):
            answer = answer(item)
        if isinstance(answer, Exception):
            raise answer
        return StructuredReply(SummaryDraft(line=answer), Usage(10, 5), 0.001, None)


class BySurname(FakeSummaryWriter):
    """Answers by the card's player name: a dict of name -> line | Exception | Event."""

    def __init__(self, answers: dict[str, Any], model: str = "fake/model") -> None:
        super().__init__(model=model)
        self.by_name = answers

    def run(self, item):
        with self._lock:
            self.calls.append(item)
            self.threads.append(threading.current_thread())
        answer = self.by_name[item.player_name]
        if isinstance(answer, threading.Event):
            answer.wait(5)
            answer = ""
        if isinstance(answer, Exception):
            raise answer
        return StructuredReply(SummaryDraft(line=answer), Usage(10, 5), 0.001, None)


class RecordingTracer:
    def __init__(self) -> None:
        self.generations: list[dict[str, Any]] = []
        self.scores: list[tuple[str, str, str, str]] = []
        self.spans: list[dict[str, Any]] = []

    @contextmanager
    def span(self, name, input, session_id=None):
        record = {"name": name, "input": input, "outputs": []}
        self.spans.append(record)

        class Handle:
            trace_id = "span-trace"

            @staticmethod
            def update(*, output):
                record["outputs"].append(output)

        yield Handle()

    def generation(self, **kwargs):
        self.generations.append(kwargs)

    def score(self, trace_id, name, value, comment):
        self.scores.append((trace_id, name, value, comment))

    def flush(self):
        return None


def runtime(writer, tracer=None, **kwargs) -> SummaryRuntime:
    return SummaryRuntime(writer=writer, tracer=tracer or RecordingTracer(), **kwargs)
