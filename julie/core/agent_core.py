"""Execute routed intents through the guarded tool executor."""

from typing import Dict, Any
from loguru import logger

try:
    from core.router import ClassifiedIntent
    from core.tool_executor import execute_intent
except ImportError:
    from julie.core.router import ClassifiedIntent
    from julie.core.tool_executor import execute_intent

async def execute_with_verification(intent: ClassifiedIntent, db=None, *, confirmed: bool = False,
                                    capture_grant=None) -> Dict[str, Any]:
    """Execute an intent; visual verification awaits capture consent support."""
    logger.info(f"Agent Core: Planning execution for {intent.intent_type.value}")
    
    # 1. Plan (In a more advanced setup, this would query an LLM for step-by-step)
    # Here we just map the intent directly to the tool executor.
    
    # 2. Execute
    logger.info("Agent Core: Executing...")
    execution_result = await execute_intent(intent, db=db, confirmed=confirmed,
                                            capture_grant=capture_grant)
    
    if not execution_result.get("success"):
        return execution_result
        
    if execution_result.get("success"):
        execution_result["verified"] = False
            
    return execution_result
