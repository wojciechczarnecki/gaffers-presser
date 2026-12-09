from typing import Annotated, Any, TypedDict

from langgraph.graph import END, StateGraph
from pydantic import BaseModel, StringConstraints

from app.alerts.summary.card import SummaryInput, load_glossary_text, render_input
from app.content import load_prompt
from app.llm.structured import StructuredCaller, StructuredReply

SUMMARY_PROMPT = load_prompt("alert_summary")
PROMPT_VERSION = f"alert_summary@{SUMMARY_PROMPT.version}"


class SummaryDraft(BaseModel):
    line: Annotated[str, StringConstraints(strip_whitespace=True)]


class WriterState(TypedDict):
    input: SummaryInput
    reply: StructuredReply[SummaryDraft] | None


class SummaryWriter:
    def __init__(self, graph: Any, model: str) -> None:
        self._graph = graph
        self.model = model

    def run(self, item: SummaryInput) -> StructuredReply[SummaryDraft]:
        state: WriterState = {"input": item, "reply": None}
        reply = self._graph.invoke(state)["reply"]
        assert reply is not None
        return reply


def human_message(item: SummaryInput) -> str:
    return render_input(item, load_glossary_text())


def build_summary_writer(caller: StructuredCaller) -> SummaryWriter:
    def write_node(state: WriterState) -> dict[str, Any]:
        human = human_message(state["input"])
        return {"reply": caller.call_with_usage(SummaryDraft, SUMMARY_PROMPT.text, human)}

    graph: StateGraph = StateGraph(WriterState)
    graph.add_node("write", write_node)
    graph.set_entry_point("write")
    graph.add_edge("write", END)
    return SummaryWriter(graph.compile(), caller.model)
