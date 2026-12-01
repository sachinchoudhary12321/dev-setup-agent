"""LangGraph StateGraph compilation, conditional routing, and checkpointer."""

from __future__ import annotations

from typing import Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.agent.nodes import (
    dependency_analyzer_node,
    environment_configurator_node,
    error_handler_node,
    final_report_generator_node,
    human_approval_node,
    installation_planner_node,
    requirement_analyzer_node,
    software_installer_node,
    system_scanner_node,
    verification_agent_node,
)
from app.agent.state import DevSetupState


def route_after_approval(
    state: DevSetupState,
) -> Literal["software_installer", "final_report_generator"]:
    """Route to installer only when plan is explicitly approved."""
    if state.get("approval_status") == "approved":
        return "software_installer"
    return "final_report_generator"


def route_after_installer(
    state: DevSetupState,
) -> Literal["environment_configurator", "error_handler"]:
    if state.get("install_succeeded"):
        return "environment_configurator"
    return "error_handler"


def route_after_configurator(
    state: DevSetupState,
) -> Literal["verification_agent", "error_handler"]:
    if state.get("config_succeeded"):
        return "verification_agent"
    return "error_handler"


def route_after_verifier(
    state: DevSetupState,
) -> Literal["final_report_generator", "error_handler"]:
    if state.get("verification_passed"):
        return "final_report_generator"
    return "error_handler"


def route_after_error(
    state: DevSetupState,
) -> Literal["software_installer", "final_report_generator"]:
    if state.get("retrying"):
        return "software_installer"
    return "final_report_generator"


def build_devsetup_graph(*, checkpointer: MemorySaver | None = None):
    """Build and compile the 10-node DevSetup AI LangGraph workflow."""
    graph = StateGraph(DevSetupState)

    graph.add_node("requirement_analyzer", requirement_analyzer_node)
    graph.add_node("system_scanner", system_scanner_node)
    graph.add_node("dependency_analyzer", dependency_analyzer_node)
    graph.add_node("installation_planner", installation_planner_node)
    graph.add_node("human_approval", human_approval_node)
    graph.add_node("software_installer", software_installer_node)
    graph.add_node("environment_configurator", environment_configurator_node)
    graph.add_node("verification_agent", verification_agent_node)
    graph.add_node("error_handler", error_handler_node)
    graph.add_node("final_report_generator", final_report_generator_node)

    graph.add_edge(START, "requirement_analyzer")
    graph.add_edge("requirement_analyzer", "system_scanner")
    graph.add_edge("system_scanner", "dependency_analyzer")
    graph.add_edge("dependency_analyzer", "installation_planner")
    graph.add_edge("installation_planner", "human_approval")

    graph.add_conditional_edges(
        "human_approval",
        route_after_approval,
        {
            "software_installer": "software_installer",
            "final_report_generator": "final_report_generator",
        },
    )
    graph.add_conditional_edges(
        "software_installer",
        route_after_installer,
        {
            "environment_configurator": "environment_configurator",
            "error_handler": "error_handler",
        },
    )
    graph.add_conditional_edges(
        "environment_configurator",
        route_after_configurator,
        {
            "verification_agent": "verification_agent",
            "error_handler": "error_handler",
        },
    )
    graph.add_conditional_edges(
        "verification_agent",
        route_after_verifier,
        {
            "final_report_generator": "final_report_generator",
            "error_handler": "error_handler",
        },
    )
    graph.add_conditional_edges(
        "error_handler",
        route_after_error,
        {
            "software_installer": "software_installer",
            "final_report_generator": "final_report_generator",
        },
    )
    graph.add_edge("final_report_generator", END)

    memory = checkpointer or MemorySaver()
    return graph.compile(checkpointer=memory)
