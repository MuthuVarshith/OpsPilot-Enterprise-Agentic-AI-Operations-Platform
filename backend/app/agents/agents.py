"""The agents: seven for incidents and two for bugs. Each has one job, its own tools and its own output type."""

from __future__ import annotations

from typing import Any

from app.agents.base import Agent, AgentRun, InvestigatorAgent, ToolUsingAgent, untrusted
from app.agents.code_agents import FixAgent, ReproductionAgent
from app.agents.contracts import (
    InvestigationPlan,
    RemediationProposal,
    RootCauseReport,
    TriageReport,
    VerificationOpinion,
)


class TriageAgent(Agent):
    name, title = "triage_agent", "Incident Triage Agent"
    role = """
Read a new ticket and turn it into a structured triage report.
- severity: critical means a core function is down for many users. high means a core function is badly degraded. medium means partial or limited impact. low means cosmetic or no user impact.
- Choose the service from the catalogue you are given. Use null when the ticket does not point to one. Do not guess.
- List what is missing that would change how you investigate.
"""

    async def triage(
        self, run: AgentRun, incident: dict[str, Any], services: list[dict[str, Any]]
    ) -> TriageReport:
        prompt = f"Service catalogue:\n{untrusted(services)}\n\nTicket:\n{untrusted(incident)}\n\nWrite the triage report."
        return await self.decide(run, prompt, TriageReport, {"incident": incident, "services": services})

    async def plan(self, run: AgentRun, brief: dict[str, Any]) -> InvestigationPlan:
        prompt = f"""
Plan the next round of investigation. Available investigators:
- log_agent: application logs and exceptions
- infra_agent: health, metrics, dependencies, deployments, configuration changes, containers
- knowledge_agent: runbooks, guides and reports of earlier incidents

They work at the same time and cannot see each other's results. Give each one you need a single specific objective. In the first round normally use all three. In later rounds use only those who can answer the open questions.

What is known so far:
{untrusted(brief)}""".strip()
        request_context = {**brief, "stage": "plan"}
        return await self.decide(run, prompt, InvestigationPlan, request_context)


class LogAgent(InvestigatorAgent):
    name, title = "log_agent", "Log Investigation Agent"
    allowed_tools = frozenset({"search_logs", "get_error_groups"})
    role = """
Find out what the logs show about an incident.
- Start with grouped errors, then read individual lines around the first failure.
- Note when each kind of error first appeared, how often it repeats and which version logged it.
- Look for events shortly before the first error, such as deployments and configuration changes.
- If the suspected service logs nothing unusual, look across all services.
"""


class InfraAgent(InvestigatorAgent):
    name, title = "infra_agent", "Infrastructure Health Agent"
    allowed_tools = frozenset(
        {
            "check_api_health",
            "query_metrics",
            "get_service_status",
            "get_service_dependencies",
            "get_deployments",
            "get_service_config",
            "get_container_health",
        }
    )
    required_tools = frozenset({"get_deployments", "get_service_config"})
    role = """
Find out what state the affected service and its dependencies are in.
- Check health and metrics first. Compare the start and the end of the period to see what changed and what did not.
- Then look for what changed: recent deployments and configuration changes, with their times.
- Check dependencies, so that a failing dependency is not mistaken for a fault in the service itself.
- Report normal values too when they rule something out, for example steady traffic.
"""


class KnowledgeAgent(InvestigatorAgent):
    name, title = "knowledge_agent", "Knowledge Retrieval Agent"
    allowed_tools = frozenset({"search_documentation", "find_similar_incidents", "get_document_chunk"})
    role = """
Find internal documentation and earlier incidents that apply to this incident.
- Search with symptoms and error text, not with the whole ticket. Try other words if the first results do not fit.
- Report a passage only if it is really about this situation. A search always returns something, and that does not make it relevant.
- Say exactly what a document says. If nothing relevant exists, say that.
- An earlier incident with the same symptoms is a lead, not proof that the cause is the same.
"""


class RootCauseAgent(Agent):
    name, title = "root_cause_agent", "Root Cause Analysis Agent"
    role = """
Work out the most likely causes from the collected evidence.
- Give up to three causes, most likely first. Include a real alternative if the evidence leaves one open.
- Cite evidence by ref, such as E4, both for and against each cause. Cite only refs you were given.
- Prefer causes that explain when the problem started. Something that changed just before is stronger than something that was always there.
- confidence is how likely the cause is given this evidence: 0.5 means as likely as not. Documentation shows that a cause is possible, not that it happened here.
- A symptom such as "the service returns errors" is not a cause.
- Set needs_more_evidence only if a specific question could change the ranking and the investigators have tools to answer it.
- If an earlier remediation attempt failed, take that as evidence about its cause.
"""

    async def analyse(self, run: AgentRun, brief: dict[str, Any]) -> RootCauseReport:
        prompt = (
            f"Incident, evidence and earlier attempts:\n{untrusted(brief)}\n\nWrite the root cause report."
        )
        return await self.decide(run, prompt, RootCauseReport, brief)


class RemediationAgent(Agent):
    name, title = "remediation_agent", "Remediation Planning Agent"
    role = """
Propose how to fix the most likely cause.
- You can only propose actions from the list you are given, with arguments that fit their schema. You cannot run them. A person decides.
- Propose the smallest set of actions that removes the cause, normally one. Prefer reversible ones. Say plainly if an action only relieves symptoms.
- If a release or a setting change caused the problem, prefer the action that undoes it. A restart leaves the faulty version running, so the problem comes back.
- Do not repeat an action that already failed for this incident.
- If no listed action fits, or the cause is too uncertain to act on, return no actions and describe manual steps.
- Name real risks: who is affected while the action runs and what could get worse.
"""

    async def propose(self, run: AgentRun, brief: dict[str, Any], problems: list[str]) -> RemediationProposal:
        prompt = f"Situation and available actions:\n{untrusted(brief)}\n\nWrite the remediation plan."
        if problems:
            prompt += "\n\nYour previous plan was refused by validation. Correct it: " + "; ".join(problems)
        return await self.decide(run, prompt, RemediationProposal, brief)


class VerificationAgent(ToolUsingAgent):
    name, title = "verification_agent", "Verification Agent"
    allowed_tools = InfraAgent.allowed_tools | LogAgent.allowed_tools
    role = """
Judge whether an incident is over after an action was applied.
- You get measurements from before and after. Use tools if you need more, such as whether new errors are still being logged.
- Errors logged before the action are expected. Only what happens after it counts.
- recovered is true only if the measurements show it. An action that ran without an error is not proof of recovery.
- Point out signs that the problem could return, for example a value that is climbing again.
"""

    async def verify(self, run: AgentRun, brief: dict[str, Any]) -> VerificationOpinion:
        messages = await self.gather(
            run, f"Action and measurements:\n{untrusted(brief)}\n\nCheck whether the incident is over.", brief
        )
        return await self.conclude(run, messages, "Write your verdict now.", VerificationOpinion, brief)


AGENTS: dict[str, Agent] = {
    a.name: a
    for a in (
        TriageAgent(),
        LogAgent(),
        InfraAgent(),
        KnowledgeAgent(),
        RootCauseAgent(),
        RemediationAgent(),
        VerificationAgent(),
        ReproductionAgent(),
        FixAgent(),
    )
}
