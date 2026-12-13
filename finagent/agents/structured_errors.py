"""Error types the interface reports as readable messages instead of crashing.

Grouped in one place so the interface and future tools agree on what counts as
an expected, recoverable problem (closed gate, missing artifact, provider error...).
"""
from finagent.artifacts.baseline import BaselineError
from finagent.artifacts.manifest import ManifestError
from finagent.artifacts.workspace import WorkspaceError
from finagent.llm.config import ConfigError
from finagent.llm.gateway import GatewayError
from finagent.llm.structured import StructuredOutputError
from finagent.orchestrator.context import ContextError
from finagent.orchestrator.orchestrator import OrchestratorError

RECOVERABLE_ERRORS: tuple[type[Exception], ...] = (
    ManifestError,          # includes GateClosed and InvalidTransition
    OrchestratorError,
    ContextError,
    ConfigError,
    GatewayError,           # includes LLMCallError and CacheMissError
    StructuredOutputError,
    BaselineError,
    WorkspaceError,
    ValueError,             # includes Pydantic validation errors
)
