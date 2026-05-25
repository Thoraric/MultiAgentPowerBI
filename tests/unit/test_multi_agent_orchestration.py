import threading

from src.company_assistant.agents import PlannerAgent
from src.company_assistant.service import CompanyAssistantService


def test_planner_assigns_required_agent_sequence():
    planner = PlannerAgent()
    plan = planner.plan(
        mode='propose',
        request_text='Use PBVIZ to improve this chart and add a DAX measure in the PBIP semantic model.',
        require_approval=False,
    )

    sequence = plan.get('agent_sequence') or []
    assert 'orchestrator_agent' in sequence
    assert 'chat_agent' in sequence
    assert 'pbviz_agent' in sequence
    assert 'microsoft_mcp_agent_pbip_editor_agent' in sequence
    assert 'database_agent' in sequence

    specialist = plan.get('specialist_requests') or {}
    assert specialist.get('pbviz_agent') is True
    assert specialist.get('mcp_pbip_editor_agent') is True


def test_submit_request_records_specialist_artifacts():
    service = CompanyAssistantService()
    run = service.submit_request(
        project_id='unit-test-project',
        mode='propose',
        request_text='Prepare database schema and PBVIZ recommendations for this dashboard update.',
        require_approval=False,
        target_environment='dev',
    )

    artifact_types = {artifact.get('type') for artifact in run.artifacts}
    assert 'planner_decision' in artifact_types
    assert 'agent_sequence' in artifact_types
    assert 'database_agent' in artifact_types
    assert 'pbviz_agent' in artifact_types


def test_planner_enables_lists_and_sharepoint_specialists():
    planner = PlannerAgent()
    plan = planner.plan(
        mode='analyze',
        request_text='Analyze the Microsoft Lists backlog and related Excel files on SharePoint.',
        require_approval=False,
    )

    sequence = plan.get('agent_sequence') or []
    assert 'microsoft_lists_agent' in sequence
    assert 'sharepoint_files_agent' in sequence

    specialist = plan.get('specialist_requests') or {}
    assert specialist.get('microsoft_lists_agent') is True
    assert specialist.get('sharepoint_files_agent') is True


def test_submit_request_includes_lists_and_sharepoint_artifacts(monkeypatch):
    service = CompanyAssistantService()
    monkeypatch.setattr(
        type(service._microsoft_lists_agent),
        'inspect_access',
        lambda _self, _request_text: {
            'agent': 'microsoft_lists_agent',
            'available': True,
            'matching_lists': [{'site_name': 'Contoso', 'list_name': 'Backlog'}],
            'sites': [],
            'errors': [],
        },
    )
    monkeypatch.setattr(
        type(service._sharepoint_files_agent),
        'inspect_access',
        lambda _self, _request_text: {
            'agent': 'sharepoint_files_agent',
            'available': True,
            'matching_files': [{'site_name': 'Contoso', 'file_name': 'pipeline.xlsx'}],
            'sites': [],
            'errors': [],
        },
    )

    run = service.submit_request(
        project_id='unit-test-project',
        mode='analyze',
        request_text='Review backlog lists and pipeline.xlsx on SharePoint.',
        require_approval=False,
        target_environment='dev',
    )

    artifact_types = {artifact.get('type') for artifact in run.artifacts}
    assert 'microsoft_lists_agent' in artifact_types
    assert 'sharepoint_files_agent' in artifact_types
    assert 'parallel_execution' in artifact_types


def test_parallel_runner_executes_independent_tasks_concurrently():
    service = CompanyAssistantService()
    left_started = threading.Event()
    right_started = threading.Event()

    def left_task() -> bool:
        left_started.set()
        saw_peer = right_started.wait(0.2)
        return saw_peer

    def right_task() -> bool:
        right_started.set()
        saw_peer = left_started.wait(0.2)
        return saw_peer

    results = service._run_parallel_tasks(
        {
            'left': left_task,
            'right': right_task,
        }
    )

    assert results.get('left') is True
    assert results.get('right') is True
