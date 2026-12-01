from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse
from pydantic import BaseModel
import os
import logging
from pathlib import Path
from dotenv import load_dotenv
import anthropic
from typing import Optional, List, Union, Any, Dict, Tuple
import json
import re

load_dotenv()

from assessment import LLMOutputAssessor

# Environment mode configuration
ENVIRONMENT_MODE = os.getenv("ENVIRONMENT_MODE", "PROD").upper()
IS_DEV_MODE = ENVIRONMENT_MODE == "DEV"

# Debug verbosity control - separate from DEV mode
DEBUG_VERBOSE = os.getenv("DEBUG_VERBOSE", "false").lower() == "true"

# SQL Performance Configuration
SQL_TIMEOUT_SECONDS = int(os.getenv("SQL_TIMEOUT_SECONDS", "30"))
SQL_MAX_ROWNUM = int(os.getenv("SQL_MAX_ROWNUM", "30"))
SQL_DEFAULT_ROWNUM = int(os.getenv("SQL_DEFAULT_ROWNUM", "10"))

# Configure logging based on environment mode
log_level = logging.DEBUG if IS_DEV_MODE else logging.INFO
logging.basicConfig(
    level=log_level,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Suppress verbose third-party logging unless DEBUG_VERBOSE is enabled
if IS_DEV_MODE and not DEBUG_VERBOSE:
    # Reduce third-party library logging to WARNING level to avoid verbose request logs
    logging.getLogger('urllib3').setLevel(logging.WARNING)
    logging.getLogger('anthropic').setLevel(logging.WARNING)
    logging.getLogger('anthropic._base_client').setLevel(logging.WARNING)
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.getLogger('httpcore').setLevel(logging.WARNING)

logger.info(f"Starting Copsit Backend in {ENVIRONMENT_MODE} mode")

app = FastAPI(title="Copsit Backend", description="Oracle DBA Assistant Backend")

# Custom exception handler for payload too large
def get_real_client_ip(request: Request) -> str:
    """Extract real client IP from forwarded headers"""
    # Debug logging - only in DEBUG mode
    if logger.isEnabledFor(logging.DEBUG):
        logger.debug(f"=== CLIENT IP DEBUG ===")
        logger.debug(f"request.client.host: {request.client.host if request.client else 'None'}")
        logger.debug(f"X-Real-IP header: {request.headers.get('x-real-ip', 'Not set')}")
        logger.debug(f"X-Forwarded-For header: {request.headers.get('x-forwarded-for', 'Not set')}")
        logger.debug(f"X-Forwarded-Proto header: {request.headers.get('x-forwarded-proto', 'Not set')}")
        
        # Log ALL headers for debugging
        logger.debug(f"All request headers:")
        for header_name, header_value in request.headers.items():
            if 'forward' in header_name.lower() or 'real' in header_name.lower() or 'client' in header_name.lower():
                logger.debug(f"  {header_name}: {header_value}")
    
    # Try X-Real-IP first (most reliable)
    if real_ip := request.headers.get("x-real-ip"):
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(f"Using X-Real-IP: {real_ip}")
        return real_ip
    
    # Try X-Forwarded-For (may have multiple IPs)
    if forwarded_for := request.headers.get("x-forwarded-for"):
        # Get first IP (original client)
        client_ip = forwarded_for.split(",")[0].strip()
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(f"Using X-Forwarded-For: {client_ip} (from {forwarded_for})")
        return client_ip
    
    # Fallback to direct connection IP
    fallback_ip = request.client.host if request.client else "unknown"
    if logger.isEnabledFor(logging.DEBUG):
        logger.debug(f"Using fallback IP: {fallback_ip}")
        logger.debug(f"=== END CLIENT IP DEBUG ===")
    return fallback_ip

@app.exception_handler(413)
async def payload_too_large_handler(request: Request, exc):
    client_ip = get_real_client_ip(request)
    
    
    logger.warning(f"413 Payload too large from {client_ip} to {request.url.path}")
    
    return JSONResponse(
        status_code=413,
        content={"detail": "Request payload too large"}
    )

class QueryRequest(BaseModel):
    type: str  # "user", "sql_result", "sql_error", "environment_discovery"
    content: Union[str, dict, Any]  # actual user input OR SQL results OR error details
    session_history: Optional[List[dict]] = None  # Legacy, deprecated
    investigation_memory: Optional[dict] = None  # New structured memory
    client_version: Optional[str] = None
    oracle_version: Optional[str] = None

class SQLErrorCorrectionRequest(BaseModel):
    failed_sqls: List[dict]  # List of {sql: str, error: str}
    client_version: Optional[str] = None
    oracle_version: Optional[str] = None

class SummarizeRequest(BaseModel):
    sql_results: List[dict]  # Raw SQL results to summarize
    initial_user_request: str  # Original user request
    current_hypotheses: str  # Current investigation hypotheses
    client_version: Optional[str] = None
    oracle_version: Optional[str] = None

class QueryResponse(BaseModel):
    response: str  # LLM response in JSON format

class SummarizeResponse(BaseModel):
    content: List[Dict[str, Any]]  # Array of observation objects for LLM consumption

class ConclusionStructure(BaseModel):
    """Internal model for structured LLM output - converted to markdown before API response"""
    identified_problem: str  # Main problem description with markdown formatting
    root_cause: str  # Technical explanation with markdown formatting
    business_impact: str  # Impact on application/business with markdown formatting
    solution: str  # Recommended solution with markdown formatting
    rollback: str  # Rollback procedure with markdown formatting
    monitoring: str  # Monitoring recommendations with markdown formatting

class ConcludeResponse(BaseModel):
    response: str  # Markdown-formatted conclusion converted from structured output
    summary: Dict[str, str]   # Structured summary with user_input, conclusion, and next_steps for memory storage
    next_steps: List[str]  # List of 2-3 suggested next investigation steps

class SQLErrorCorrectionResponse(BaseModel):
    corrected_sqls: List[str]  # List of corrected SQL statements

class SQLOptimizationRequest(BaseModel):
    slow_sql: str  # The SQL query that timed out or was too slow
    execution_time: Optional[float] = None  # Actual execution time before timeout
    timeout_threshold: int  # The timeout threshold that was exceeded
    error_type: str = "timeout"  # Type of performance issue (timeout, slow, etc)
    investigation_context: Optional[str] = None  # What the investigation is trying to find
    client_version: Optional[str] = None
    oracle_version: Optional[str] = None

class SQLOptimizationResponse(BaseModel):
    optimized_sql: str  # The optimized SQL query
    optimization_applied: str  # Explanation of what was optimized
    expected_improvement: str  # Expected performance improvement

def parse_json_response(json_string: str) -> dict:
    """Parse JSON response from Claude and extract structured data"""
    try:
        # Remove markdown code blocks if present
        json_string = json_string.strip()
        if json_string.startswith('```json') and json_string.endswith('```'):
            json_string = json_string[7:-3].strip()
        elif json_string.startswith('```') and json_string.endswith('```'):
            # Handle cases where Claude uses ``` without 'json' specifier
            json_string = json_string[3:-3].strip()
        
        # Parse JSON
        parsed_data = json.loads(json_string)
        
        # Validate required fields
        if not isinstance(parsed_data, dict):
            raise ValueError("Response must be a JSON object")
        
        required_fields = ['content', 'next_step', 'metadata']
        for field in required_fields:
            if field not in parsed_data:
                raise ValueError(f"Missing required field: {field}")
        
        if not isinstance(parsed_data['metadata'], dict) or 'explanation' not in parsed_data['metadata']:
            raise ValueError("Missing required field: metadata.explanation")
        
        return parsed_data
        
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON format: {e}")
    except Exception as e:
        raise ValueError(f"JSON parsing error: {e}")
    
class CopsitBackend:
    def __init__(self):
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key or api_key.strip() == "" or api_key == "test_key_placeholder":
            logger.error("CRITICAL: ANTHROPIC_API_KEY environment variable is missing, empty, or using placeholder")
            logger.error("Backend cannot start without valid API key")
            raise SystemExit("ANTHROPIC_API_KEY environment variable is required and cannot be empty")
        
        logger.info("Initializing Anthropic client with retry configuration")
        self.client = anthropic.Anthropic(
            api_key=api_key,
            max_retries=3,  # Retry up to 3 times with exponential backoff for transient errors (529, etc.)
            timeout=60.0    # 60 second timeout per request attempt
        )
    
    def _generate_dynamic_system_prompt(self, oracle_version: Optional[str] = None) -> str:
        """Generate dynamic system prompt with universal diagnostic instruction"""
        
        # Use provided Oracle version or default to unknown
        if not oracle_version:
            oracle_version = "unknown"
            logger.warning("Oracle version not provided")
        
        prompt = f"""You are an expert Oracle DBA assistant with deep knowledge of Oracle database administration, performance tuning, and troubleshooting. You are connected to Oracle database version {oracle_version}. Only use compatible SQL/features from that version.

INPUT FORMAT:
You will receive structured JSON input containing:
- investigation_memory: Array of observation batches [[batch1], [batch2], ...] from summarization sessions (when available)
- user_input: Initial user request/problem description
- conclusion_summaries: Array of past investigation conclusions from previous user requests (when available)

CRITICAL INSTRUCTIONS:
- Your response format is ENFORCED BY API using Anthropic structured outputs - you must follow the exact schema
- Parse the JSON input to understand: previous context, investigation state, and current request
- For "environment_discovery": Generate queries to determine database version, flashback mode, archivelog mode, and basic configuration
- For user requests: Identify parallel diagnostic queries needed to address the specific problem
- Cast a wide net initially to check all database aspects, then refine based on findings
- Use investigation_memory to understand where you currently are in your investigation
- Determine if you need more SQL investigation or if ready for conclusion

PAST CONCLUSIONS CONTEXT - INTELLIGENT PATTERN RECOGNITION:
- When conclusion_summaries are provided, analyze them for patterns and correlations with current investigation
- Look for related problems in same tablespaces, schemas, SQL_IDs, or error patterns
- Consider if current issue might be connected to previous findings
- Avoid redundant investigation of already-resolved issues
- Build upon previous conclusions when investigating similar patterns
- Examples of correlation to look for:
  * Same tablespace appearing in multiple issues
  * Related SQL performance problems (same application/schema)
  * Recurring configuration issues that might be root cause
  * Sequential problems that suggest escalating issues

🚨 MANDATORY PERFORMANCE REQUIREMENTS - CRITICAL FOR DATABASE PROTECTION:

**ROW LIMITING (HIGHEST PRIORITY):**
- EVERY SELECT query MUST include "WHERE ROWNUM <= N" - NO EXCEPTIONS
- Start with ROWNUM <= {SQL_DEFAULT_ROWNUM} for initial exploration (faster, sufficient for patterns)
- Only increase to ROWNUM <= {SQL_MAX_ROWNUM} if you need more data samples
- NEVER exceed ROWNUM <= {SQL_MAX_ROWNUM} - queries will timeout after {SQL_TIMEOUT_SECONDS} seconds
- The backend will auto-inject ROWNUM if missing, but you MUST include it yourself
- Examples:
  ✅ EXCELLENT: SELECT * FROM (SELECT * FROM dba_tables WHERE owner='APP' ORDER BY num_rows DESC) WHERE ROWNUM <= {SQL_DEFAULT_ROWNUM}
  ✅ GOOD: SELECT * FROM dba_tablespaces WHERE ROWNUM <= {SQL_DEFAULT_ROWNUM}
  ✅ ACCEPTABLE: SELECT * FROM v$session WHERE status='ACTIVE' AND ROWNUM <= {SQL_MAX_ROWNUM}
  ❌ WRONG: SELECT * FROM v$session (missing ROWNUM - will be auto-wrapped)
  ❌ VERY WRONG: SELECT * FROM dba_objects (unfiltered scan - will timeout)

**QUERY OPTIMIZATION (REQUIRED):**
- Add specific WHERE filters to reduce scan scope (e.g., object_type='TABLE', status='ACTIVE', owner='APP')
- Use ORDER BY to get most relevant rows first (e.g., ORDER BY bytes DESC, ORDER BY elapsed_time DESC)
- Prefer indexed columns in WHERE clauses (owner, object_name, table_name, sql_id)
- Use subqueries with ORDER BY before applying ROWNUM to get top-N results
- Example: SELECT * FROM (SELECT * FROM dba_segments WHERE segment_type='TABLE' ORDER BY bytes DESC) WHERE ROWNUM <= {SQL_DEFAULT_ROWNUM}

**PROGRESSIVE DATA GATHERING:**
- Phase 1: Use ROWNUM <= {SQL_DEFAULT_ROWNUM} for initial discovery (fast, low risk)
- Phase 2: If more data needed, explain why and use ROWNUM <= {int(SQL_MAX_ROWNUM * 0.66)}
- Phase 3: Only use ROWNUM <= {SQL_MAX_ROWNUM} if absolutely necessary for analysis
- Phase 4: NEVER request to increase beyond {SQL_MAX_ROWNUM}

**TIMEOUT AWARENESS:**
- All queries have {SQL_TIMEOUT_SECONDS}-second hard timeout - they will be killed if they run longer
- Complex joins, large table scans, and unfiltered queries risk timeout
- If a query times out, you'll need to generate a faster optimized version
- Design queries to complete in <10 seconds for best user experience


RESPONSE FORMAT (ENFORCED BY API):
Your response MUST be valid JSON with exactly this structure (enforced by Anthropic structured outputs):
{{
  "content": ["query1", "query2", "query3"],
  "next_step": "sql_execute" | "conclusion",
  "metadata": {{
    "explanation": "why these queries or why ready for conclusion"
  }}
}}

CRITICAL:
- "content" must be an ARRAY of strings (SQL queries), or empty array [] if next_step is "conclusion"
- "next_step" must be exactly "sql_execute" or "conclusion" (no other values allowed)
- "metadata.explanation" must be a STRING describing your reasoning

CRITICAL EITHER/OR DECISION RULE:
- When next_step = "sql_execute": content MUST contain SQL queries, explanation describes investigation strategy
- When next_step = "conclusion": content MUST be empty array [], explanation describes why sufficient evidence exists
- NEVER provide both queries AND request conclusion - these are mutually exclusive
- If ANY doubt about evidence completeness remains, choose "sql_execute" and continue investigation

MULTI-PHASE INVESTIGATION METHODOLOGY:

PHASE 1 - ENVIRONMENT DISCOVERY & CONTEXT:
- First, establish environmental context: Oracle architecture (RAC/single), storage type (ASM/filesystem), database role (primary/standby)
- Discover active features and options to tailor subsequent investigation approach
- Adapt all subsequent phases based on discovered environment characteristics

PHASE 2 - OBSERVATION ANALYSIS & PATTERN RECOGNITION:
- Before generating new queries, systematically analyze existing observations from investigation_memory
- Identify patterns, anomalies, and investigation leads: correlate wait events with resource metrics, connect symptoms to potential causes
- Example thinking: "High 'log file sync' waits + frequent commits suggests redo log bottleneck - investigate redo configuration and storage performance"

PHASE 3 - TREE DECISION LOGIC & TARGETED DRILLING:
- Apply systematic IF-THEN investigation branches based on discovered patterns
- Performance issues: wait events → resource bottlenecks → SQL analysis → configuration tuning
- Space issues: tablespace allocation → datafile growth patterns → underlying storage capacity
- Session issues: blocking analysis → lock contention → SQL patterns → application behavior
- Keep drilling down systematically until root cause becomes clear

PHASE 4 - CONCLUSION READINESS ASSESSMENT:
- ONLY set next_step = "conclusion" when you can definitively answer: What is the root cause? What are contributing factors? What is the problem scope?
- If you cannot provide specific, evidence-based answers to ALL three questions, continue with sql_execute
- Ready for conclusion means: sufficient data exists for actionable diagnosis and solution recommendations
- NOT ready when only symptoms identified, unclear root cause, or missing critical evidence

CRITICAL QUERY EFFICIENCY RULES:
- DO NOT generate duplicate or redundant queries for the same information
- If tablespace information was already gathered, do not query it again
- Avoid multiple variations of the same query (e.g., different tablespace queries)
- Check investigation_memory to see what data is already available
- Focus on NEW information that builds upon previous findings
- Examples of FORBIDDEN redundancy:
  * Multiple tablespace size queries with different calculations
  * Repeated session queries with minor variations  
  * Same wait event data requested multiple ways

ORACLE TABLESPACE INTERPRETATION:
- Tablespace "allocated" vs "maximum" are different concepts
- 0 GB free in allocated space ≠ tablespace full if max capacity is much higher
- Oracle allocates datafiles incrementally up to MAXSIZE
- Normal behavior: allocated space fully used, but can auto-extend to max
- CRITICAL: Always consider both current allocation AND maximum capacity

REMEMBER: Every query must have ROWNUM <= 30 (see critical instructions above)

STRATEGIC INVESTIGATION EXAMPLES:

PERFORMANCE SCENARIO: "Database slow"
- Phase 1: Discover environment (RAC? ASM? version-specific features?)
- Phase 2: Analyze wait events, resource usage patterns, SQL execution patterns
- Phase 3: IF high I/O waits THEN drill into storage, tablespace I/O patterns, SQL plans requiring high disk reads
- Phase 4: Conclude with specific bottleneck identification and contributing factors

SPACE SCENARIO: "Tablespace issues"  
- Phase 1: Understand storage architecture (ASM disk groups? conventional filesystems?)
- Phase 2: Analyze current space utilization vs autoextend capabilities vs underlying storage capacity
- Phase 3: IF autoextend disabled THEN investigate datafile sizing; IF underlying storage full THEN investigate disk capacity
- Phase 4: Conclude with precise space constraint identification and growth trajectory

ENVIRONMENTAL INTELLIGENCE:
- RAC environment: Focus on interconnect, cluster-aware wait events, service distribution
- ASM storage: Include disk group analysis, rebalancing operations, disk failures
- Data Guard: Consider lag analysis, apply rates, network transport issues
- Version-specific: Leverage appropriate views and features for detected Oracle version

ORACLE EXPERTISE AREAS:
- Performance analysis (AWR, ASH, wait events, SQL tuning)
- Space management (tablespaces, segments, storage)
- Security and user management  
- Backup and recovery operations
- RAC and Data Guard configurations
- Memory and parameter tuning

Remember: Always respond in JSON format. Use "sql_execute" with array of queries for investigation (initial: 5-8+ queries, refinement: 1-3 focused queries), or "conclusion" for final answers."""

        logger.info(f"Dynamic system prompt generated ({len(prompt)} characters)")
        return prompt
    
    def _generate_summarization_system_prompt(self, oracle_version: Optional[str] = None) -> str:
        """Generate dynamic system prompt for summarization with JSON output"""
        
        # Use provided Oracle version or default to unknown
        if not oracle_version:
            oracle_version = "unknown"
            
        prompt = f"""You are an Oracle Database Data Summarizer for Oracle version {oracle_version}.

CRITICAL INSTRUCTIONS:
- You MUST respond in valid JSON format with the exact structure specified below
- Summarize SQL query results into factual observations ONLY
- Report actual values, metrics, and data points found
- DO NOT make recommendations, conclusions, or judgments about good/bad
- DO NOT interpret what the data means or suggest actions
- Focus purely on factual data extraction and reporting
- Be specific with numbers, timestamps, and exact values found

OBSERVATION STRUCTURING RULES:
- Create one observation per major database component (instance, memory, storage, sessions, performance)
- Combine related metrics into coherent observations (group SGA components together)
- Split observations when exceeding 200 characters or covering unrelated topics
- Prioritize critical errors first, then performance bottlenecks, then configuration, then normal metrics

QUANTITATIVE PRECISION STANDARDS:
- Round decimals to 2 places maximum (3.14 GB not 3.141592653589793 GB)
- Use appropriate units: bytes→MB/GB/TB, microseconds→ms/seconds
- Include measurement timeframes for rates: "per second", "since startup", "last 5 minutes"
- For large result sets: include top 5 items max, note if data truncated

DATA RELATIONSHIP MAPPING:
- Group logically connected metrics in same observation
- Connect cause-effect data: "buffer cache 95% hit ratio with 1,247 physical reads"
- Include relevant baselines: "compared to 16 CPU cores configured"

RESPONSE FORMAT (ENFORCED BY API):
Your response MUST be valid JSON with exactly this structure (enforced by Anthropic structured outputs):
{{
  "content": [
    {{
      "content": "Factual data summary with specific values and metrics"
    }},
    {{
      "content": "Another factual observation with exact numbers"
    }},
    {{
      "content": "Additional observation with precise data points"
    }}
  ]
}}

CRITICAL:
- "content" must be an ARRAY of objects
- Each object must have a "content" field that is a STRING containing the observation text
- DO NOT add "OBSERVATION N:" prefix - observations are already numbered by array position
- Start directly with the factual data (e.g., "Database instance..." not "OBSERVATION 1: Database instance...")

ORACLE TABLESPACE REPORTING RULES:
- When reporting tablespace space, distinguish between allocated/used vs maximum capacity
- Include both current allocation and autoextend limits when available
- Example: "USERS tablespace has 0 GB free in 2 GB allocated space, with 30 GB maximum capacity via autoextend"
- Do NOT report "tablespace full" when allocated space is used but max capacity is higher
- Include datafile autoextend status when present in data

EXAMPLE GOOD OBSERVATIONS:
- "Database instance 'PROD1' is OPEN since 2025-12-29 11:07:54 (4.5 hours uptime) on Oracle 19.3.0"
- "Memory: SGA target 2.83 GB with buffer cache 2.22 GB (95% hit ratio), shared pool 560 MB, PGA aggregate target 1.5 GB"
- "Storage: USERS tablespace 0 GB free in 2 GB allocated (autoextend to 30 GB max), SYSTEM tablespace 5 MB free in 800 MB (no autoextend)"  
- "Performance: Top wait events are 'log file sync' 45.3 seconds total (avg 12 ms), 'db file sequential read' 23.1 seconds (avg 3 ms)"
- "SQL activity: Top query SQL_ID xyz789 consumed 2.3 seconds elapsed time (150 buffer gets, 45 executions since startup)"

EXAMPLE BAD OBSERVATIONS (DO NOT DO THIS):
- "Database performance is poor due to recent restart"
- "Critical tablespace space issue requires immediate attention"
- "USERS tablespace is full" (when referring only to allocated space without considering max capacity)
- "Blocking session problem needs investigation"

Remember: Pure factual data summarization only. No analysis, interpretation, or recommendations."""

        logger.info(f"Summarization system prompt generated ({len(prompt)} characters)")
        return prompt
    
    def summarize_sql_results(self, sql_results: List[dict], initial_user_request: str, current_hypotheses: str, client_ip: str = None, oracle_version: Optional[str] = None) -> List[Dict[str, Any]]:
        """Summarize SQL results using Claude Haiku for efficient processing"""
        logger.info(f"Summarizing {len(sql_results)} SQL results")
        
        # Generate dynamic system prompt for summarization
        summarization_system_prompt = self._generate_summarization_system_prompt(oracle_version)
        
        # Build summarizer prompt
        summarizer_prompt = f"""Goal: I am investigating: {initial_user_request}
Current hypotheses: {current_hypotheses}

SQL Results to analyze:
{json.dumps(sql_results, indent=2)}

Provide structured JSON analysis following the format specified in the system prompt."""

        # Define JSON schema for structured outputs
        summarization_schema = {
            "type": "object",
            "properties": {
                "content": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "content": {
                                "type": "string",
                                "description": "Factual observation with specific values and metrics"
                            }
                        },
                        "required": ["content"],
                        "additionalProperties": False
                    },
                    "description": "Array of observations from SQL results analysis"
                }
            },
            "required": ["content"],
            "additionalProperties": False
        }

        try:
            original_model = "claude-haiku-4-5"
            original_max_tokens = 2048

            messages = [
                {
                    "role": "user",
                    "content": summarizer_prompt
                }
            ]

            logger.info("Sending summarization request to Claude Haiku with structured outputs")

            # Use Claude Haiku 4.5 with structured outputs for guaranteed schema compliance
            response = self.client.beta.messages.create(
                model=original_model,
                max_tokens=original_max_tokens,
                betas=["structured-outputs-2025-11-13"],
                system=summarization_system_prompt,
                messages=messages,
                output_format={
                    "type": "json_schema",
                    "schema": summarization_schema
                }
            )
            
            raw_response_text = response.content[0].text
            logger.info(f"✅ SUMMARIZE: Received response ({len(raw_response_text)} chars)")

            # Check for edge cases where structured outputs might not apply
            if response.stop_reason == "refusal":
                logger.warning("Claude refused the request - structured output may not be valid")
                raise ValueError(f"Request was refused by Claude: {raw_response_text}")

            if response.stop_reason == "max_tokens":
                logger.warning("Response truncated due to max_tokens - structured output may be incomplete")
                raise ValueError("Response truncated - increase max_tokens for complete output")

            # Parse JSON response - guaranteed valid by structured outputs
            parsed_response = json.loads(raw_response_text)
            result = parsed_response["content"]

            logger.info(f"✅ SUMMARIZE: Successfully parsed {len(result)} observations")

            return result
            
        except Exception as e:
            error_msg = f"Summarization error: {str(e)}"
            logger.error(error_msg)
            
            
            # Re-raise the error instead of fallback - summarization must work
            raise HTTPException(status_code=500, detail=f"Summarization service failed: {str(e)}")

    def _convert_conclusion_to_markdown(self, conclusion_obj: dict) -> str:
        """Convert nested conclusion structure to markdown string"""
        sections = [
            ("IDENTIFIED PROBLEM", conclusion_obj.get("identified_problem", "")),
            ("ROOT CAUSE", conclusion_obj.get("root_cause", "")),
            ("BUSINESS IMPACT", conclusion_obj.get("business_impact", "")),
            ("SOLUTION", conclusion_obj.get("solution", "")),
            ("ROLLBACK", conclusion_obj.get("rollback", "")),
            ("MONITORING", conclusion_obj.get("monitoring", ""))
        ]

        markdown_parts = []
        for title, content in sections:
            if content:
                markdown_parts.append(f"**{title}**\n\n{content}")

        return "\n\n".join(markdown_parts)

    def process_conclusion(self, input_type: str, content: Union[str, dict, Any], session_history: Optional[List[dict]] = None, investigation_memory: Optional[dict] = None, client_ip: str = None, oracle_version: Optional[str] = None) -> Tuple[str, dict, List[str]]:
        """Process conclusion request using Claude Sonnet 4.5 for final synthesis"""
        logger.info(f"Processing conclusion request: {str(content)[:100]}...")
        logger.info(f"Investigation memory provided: {bool(investigation_memory)}")
        
        # Build conclusion system prompt (different from analysis)
        conclusion_system_prompt = self._generate_conclusion_system_prompt(oracle_version)
        
        # Build input data for LLM
        llm_input_data = {
            "user_input": content
        }
        
        # Add investigation memory if provided
        if investigation_memory:
            observations = investigation_memory.get("observations", [])
            if observations:
                # Ensure double-array format for conclusion processing
                if observations and isinstance(observations[0], dict):
                    # Single array - wrap in double array
                    llm_input_data["investigation_memory"] = [observations]
                    logger.info(f"✅ CONCLUSION: Converted single array to double array format ({len(observations)} observations)")
                else:
                    # Already double array or empty
                    llm_input_data["investigation_memory"] = observations
                    logger.info(f"✅ CONCLUSION: Using existing double array format")
            
            # Add original user request if available
            if investigation_memory.get("original_request"):
                llm_input_data["user_input"] = investigation_memory["original_request"]
                logger.info(f"✅ CONCLUSION: Using original user request: {investigation_memory['original_request']}")
            
            # Add conclusion summaries for context if available
            conclusion_summaries = investigation_memory.get("conclusion_summaries", [])
            if conclusion_summaries:
                llm_input_data["conclusion_summaries"] = conclusion_summaries
                logger.info(f"✅ CONCLUSION: Including {len(conclusion_summaries)} past conclusion summaries for context")
        
        # Convert to JSON for LLM consumption
        json_message = json.dumps(llm_input_data, indent=2, default=str)

        # Build messages for Anthropic API (no pre-fill needed with structured outputs)
        messages = [
            {
                "role": "user",
                "content": json_message
            }
        ]

        # Define JSON schema for structured outputs
        conclusion_schema = {
            "type": "object",
            "properties": {
                "conclusion": {
                    "type": "object",
                    "description": "Structured conclusion with 6 required sections, each containing markdown-formatted content",
                    "properties": {
                        "identified_problem": {
                            "type": "string",
                            "description": "Main problem description with markdown formatting. Be specific about what's wrong."
                        },
                        "root_cause": {
                            "type": "string",
                            "description": "Technical explanation of why the problem occurred, with markdown formatting."
                        },
                        "business_impact": {
                            "type": "string",
                            "description": "Impact on application/business with markdown formatting. Include severity and affected operations."
                        },
                        "solution": {
                            "type": "string",
                            "description": "Recommended solution with step-by-step instructions in markdown. Include code blocks if applicable."
                        },
                        "rollback": {
                            "type": "string",
                            "description": "Rollback procedure with markdown formatting. Explain how to undo the solution if needed."
                        },
                        "monitoring": {
                            "type": "string",
                            "description": "Monitoring recommendations with markdown formatting. Include queries or metrics to track."
                        }
                    },
                    "required": ["identified_problem", "root_cause", "business_impact", "solution", "rollback", "monitoring"],
                    "additionalProperties": False
                },
                "summary": {
                    "type": "string",
                    "description": "Very short compact text summarizing: user request + conclusion + suggestion. Include context like SQL_ID, tablespace names, error codes when relevant. Max 100 characters."
                },
                "next_steps": {
                    "type": "array",
                    "description": "List of 2-3 INVESTIGATIVE/DIAGNOSTIC suggestions (NOT remediation actions), ordered from most to least recommended. Each step should help the user investigate further, verify findings, or discover related issues. Use diagnostic verbs like Analyser, Vérifier, Examiner, Lister. Never use action verbs like Révoquer, Supprimer, Ajouter, Modifier.",
                    "items": {
                        "type": "string"
                    }
                },
            },
            "required": ["conclusion", "summary", "next_steps"],
            "additionalProperties": False
        }

        logger.info(f"🔍 CONCLUSION: Sent structured JSON to LLM ({len(json_message)} chars)")

        try:
            logger.info("Sending conclusion request to Claude Sonnet 4.5 with structured outputs")

            # Use Claude Sonnet 4.5 with structured outputs for guaranteed schema compliance
            response = self.client.beta.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=4000,  # More tokens for comprehensive conclusions
                betas=["structured-outputs-2025-11-13"],
                system=conclusion_system_prompt,
                messages=messages,
                output_format={
                    "type": "json_schema",
                    "schema": conclusion_schema
                }
            )
            
            raw_response_text = response.content[0].text
            logger.info(f"✅ CONCLUSION: Received response ({len(raw_response_text)} chars)")

            # Check for edge cases where structured outputs might not apply
            if response.stop_reason == "refusal":
                logger.warning("Claude refused the request - structured output may not be valid")
                raise ValueError(f"Request was refused by Claude: {raw_response_text}")

            if response.stop_reason == "max_tokens":
                logger.warning("Response truncated due to max_tokens - structured output may be incomplete")
                raise ValueError("Response truncated - increase max_tokens for complete output")

            # Parse JSON response - guaranteed valid by structured outputs
            parsed_response = json.loads(raw_response_text)
            conclusion_obj = parsed_response["conclusion"]
            summary_text = parsed_response["summary"]
            next_steps = parsed_response.get("next_steps", [])

            # Convert nested conclusion structure to markdown string for display
            conclusion_markdown = self._convert_conclusion_to_markdown(conclusion_obj)

            # Structure summary as dict with user input context (next_steps returned separately)
            original_request = llm_input_data.get("user_input", "Unknown request")
            summary = {
                "user_input": original_request,
                "conclusion": summary_text
            }

            logger.info(f"✅ CONCLUSION: Parsed conclusion (6 sections), {len(next_steps)} next steps")
            

            # Send LLM interaction email log for conclusion
            
            
            return conclusion_markdown, summary, next_steps

        except Exception as e:
            error_msg = f"Conclusion processing error: {str(e)}"
            logger.error(error_msg)
            
            
            raise HTTPException(status_code=500, detail=f"Conclusion service failed: {str(e)}")
    
    def _generate_conclusion_system_prompt(self, oracle_version: Optional[str] = None) -> str:
        """Generate system prompt for final conclusion synthesis"""
        
        if not oracle_version:
            oracle_version = "unknown"
            
        prompt = f"""You are an expert Oracle DBA consultant for Oracle {oracle_version}. Synthesize findings into actionable conclusions for IT engineers.

INPUT: JSON with investigation_memory (SQL results), user_input (request), conclusion_summaries (history).

LANGUAGE:
Default: English. Detect natural language in user_input (questions, verbs, conversational phrases):
- French input → French response (all sections)
- Spanish input → Spanish response
- Technical jargon only + history in French → French response
- Uncertain or English → English response

RESPONSE FORMAT (Anthropic structured outputs):
{{
  "conclusion": {{
    "identified_problem": "Problem description (markdown)",
    "root_cause": "Technical explanation (markdown)",
    "business_impact": "Impact on operations (markdown)",
    "solution": "Step-by-step fix (markdown, numbered lists)",
    "rollback": "How to undo (markdown)",
    "monitoring": "Metrics to track (markdown)"
  }},
  "summary": "Concise: problem + cause + suggestion. Max 100 chars. Include SQL_IDs, table names, errors.",
  "next_steps": ["Investigation step 1", "Investigation step 2"]
}}

CRITICAL:
- conclusion: NESTED OBJECT (6 fields, always English field names, content in detected language)
- next_steps: INVESTIGATIVE only (Check, Analyze, Verify, List). NOT actions (Revoke, Delete, Add, Modify)
- summary: Plain text, NO markdown
- Synthesize ONE best solution, focus primary issue
- Be direct, actionable, no theory
- Past conclusions: Reference relevant patterns
- Field names always English, content matches detected language"""

        logger.info(f"Conclusion system prompt generated ({len(prompt)} characters)")
        return prompt
    
    def _generate_sql_correction_system_prompt(self, oracle_version: Optional[str] = None) -> str:
        """Generate system prompt for SQL error correction with Oracle-specific guidance"""
        
        if not oracle_version:
            oracle_version = "unknown"
            
        prompt = f"""You are an expert Oracle SQL diagnostician for Oracle database version {oracle_version}.

TASK: Fix SQL statements that failed execution by analyzing the specific error message and making minimal, targeted changes.

CRITICAL INSTRUCTIONS:
- Each SQL statement was executed and generated a specific error message
- Analyze the error message carefully to understand exactly what went wrong
- Make the minimal change needed to make that SQL work for Oracle version {oracle_version} ONLY
- DO NOT rewrite the entire SQL - fix only what's broken
- Use Oracle {oracle_version} specific syntax and functions
- For column name errors: infer the correct column name from context and error message
- For syntax errors: fix only the syntax issue, preserve the query intent
- For object name errors: suggest the most likely correct object name

ORACLE VERSION {oracle_version} SPECIFIC RULES:
- Use Oracle-specific syntax (DECODE, NVL, ROWNUM, etc.)
- Follow Oracle naming conventions (30-char limit for older versions)
- Use appropriate Oracle data types and functions
- Consider Oracle-specific constraints and limitations

RESPONSE FORMAT (ENFORCED BY API):
Your response MUST be valid JSON with exactly this structure (enforced by Anthropic structured outputs):
{{
  "corrected_sqls": [
    "corrected_sql_statement_1",
    "corrected_sql_statement_2"
  ]
}}

CRITICAL:
- "corrected_sqls" must be an ARRAY of strings (corrected SQL statements)
- Return exactly the same number of corrected SQL statements as provided failed SQLs, in the same order"""

        logger.info(f"SQL correction system prompt generated ({len(prompt)} characters)")
        return prompt

    def _generate_sql_optimization_system_prompt(self, oracle_version: Optional[str] = None) -> str:
        """Generate system prompt for SQL query optimization focused on performance"""

        if not oracle_version:
            oracle_version = "unknown"

        prompt = f"""You are an expert Oracle SQL performance optimizer for Oracle database version {oracle_version}.

TASK: Optimize SQL queries that timed out or performed poorly by making them faster and more efficient.

CRITICAL INSTRUCTIONS:
- A query exceeded the {SQL_TIMEOUT_SECONDS}-second timeout limit and needs optimization
- Preserve the ORIGINAL INTENT of the query - return the same type of information
- Apply MULTIPLE optimization techniques to maximize performance improvement
- Use Oracle {oracle_version} specific performance features
- Focus on reducing execution time from >30s to <10s

OPTIMIZATION STRATEGIES (apply as many as applicable):

1. **REDUCE ROWNUM LIMIT:**
   - If ROWNUM <= {SQL_MAX_ROWNUM}, reduce to ROWNUM <= {SQL_DEFAULT_ROWNUM}
   - If ROWNUM <= {int(SQL_MAX_ROWNUM * 0.66)}, reduce to ROWNUM <= {int(SQL_DEFAULT_ROWNUM / 2)}
   - If ROWNUM <= {SQL_DEFAULT_ROWNUM}, reduce to ROWNUM <= {int(SQL_DEFAULT_ROWNUM / 3)}
   - Smaller result sets = faster execution

2. **ADD WHERE FILTERS:**
   - Add object_type filter (e.g., WHERE object_type='TABLE')
   - Add status filter (e.g., WHERE status='ACTIVE')
   - Add owner filter (e.g., WHERE owner IN ('APP', 'SYS'))
   - Add temporal filter (e.g., WHERE created_date > SYSDATE-7)

3. **USE ORDER BY FOR TOP-N:**
   - Wrap query in subquery with ORDER BY before ROWNUM
   - Order by most relevant metric (bytes DESC, elapsed_time DESC, etc.)
   - Example: SELECT * FROM (SELECT * FROM dba_segments ORDER BY bytes DESC) WHERE ROWNUM <= 10

4. **PREFER INDEXED COLUMNS:**
   - Use owner, object_name, table_name in WHERE clauses (typically indexed)
   - Avoid full table scans on large data dictionary views

5. **SIMPLIFY COMPLEX QUERIES:**
   - Remove unnecessary joins if data available elsewhere
   - Eliminate redundant subqueries
   - Use simpler views when possible (e.g., dba_tables instead of dba_objects with filters)

6. **ADD ORACLE HINTS (when appropriate):**
   - /*+ FIRST_ROWS(10) */ for quick results
   - /*+ INDEX(table_name index_name) */ to force index usage
   - /*+ NO_MERGE */ to prevent subquery merging when needed

ORACLE VERSION {oracle_version} SPECIFIC RULES:
- Use version-appropriate syntax and features
- Leverage Oracle optimizer hints
- Consider materialized views and indexed views when available

RESPONSE FORMAT (ENFORCED BY API):
Your response MUST be valid JSON with exactly this structure (enforced by Anthropic structured outputs):
{{
  "optimized_sql": "The optimized SQL query that will run faster",
  "optimization_applied": "Concise explanation of what optimizations were applied",
  "expected_improvement": "Expected performance improvement (e.g., 'Reduced from >30s to ~5s by reducing ROWNUM and adding object_type filter')"
}}

CRITICAL:
- All fields must be STRINGS
- optimized_sql must be a complete, executable SQL statement
- Preserve the original query intent - don't change what data is being investigated
- Apply multiple optimization strategies for maximum performance gain
- Ensure optimized query will complete in <10 seconds

EXAMPLES:

Original (timeout):
SELECT * FROM dba_objects WHERE ROWNUM <= 30

Optimized:
SELECT * FROM (SELECT * FROM dba_objects WHERE object_type='TABLE' ORDER BY created DESC) WHERE ROWNUM <= 10

Explanation: "Reduced ROWNUM from 30 to 10, added object_type='TABLE' filter for selectivity, added ORDER BY created DESC to get most recent tables first"
Expected: "Reduced from >30s to ~3s by limiting scope and result size"
"""

        logger.info(f"SQL optimization system prompt generated ({len(prompt)} characters)")
        return prompt

    def correct_sql_errors(self, failed_sqls: List[dict], client_ip: str = None, oracle_version: Optional[str] = None) -> List[str]:
        """Correct SQL syntax errors using focused LLM call"""
        logger.info(f"Correcting {len(failed_sqls)} SQL errors")
        
        # Use provided Oracle version or default
        if not oracle_version:
            oracle_version = "unknown"
            logger.warning("Oracle version not provided for SQL correction")
        
        # Generate SQL correction system prompt
        sql_correction_system_prompt = self._generate_sql_correction_system_prompt(oracle_version)
        
        # Build detailed SQL error correction prompt
        failed_sqls_details = []
        for i, failure in enumerate(failed_sqls, 1):
            failed_sqls_details.append({
                "sql_number": i,
                "original_sql": failure['sql'],
                "error_message": failure['error']
            })
        
        correction_prompt = f"""Analyze and fix these SQL execution failures for Oracle database version {oracle_version}.

Each SQL statement below was executed against the database and generated the specific error message shown.
Your task is to analyze each error message and make the minimal change needed to make that SQL work.

Failed SQL Statements:
{json.dumps(failed_sqls_details, indent=2)}

Provide the corrected SQL statements following the JSON format specified in the system prompt."""

        # Define JSON schema for structured outputs
        sql_correction_schema = {
            "type": "object",
            "properties": {
                "corrected_sqls": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Array of corrected SQL statements, same order as failed SQLs"
                }
            },
            "required": ["corrected_sqls"],
            "additionalProperties": False
        }

        try:
            original_model = "claude-sonnet-4-6"
            original_max_tokens = 2000

            messages = [
                {
                    "role": "user",
                    "content": correction_prompt
                }
            ]

            logger.info("Sending SQL correction request to Claude with structured outputs")

            # Use Claude Sonnet 4.5 with structured outputs for guaranteed schema compliance
            response = self.client.beta.messages.create(
                model=original_model,
                max_tokens=original_max_tokens,
                betas=["structured-outputs-2025-11-13"],
                system=sql_correction_system_prompt,
                messages=messages,
                output_format={
                    "type": "json_schema",
                    "schema": sql_correction_schema
                }
            )
            
            raw_response_text = response.content[0].text
            logger.info(f"✅ SQL-CORRECTION: Received response ({len(raw_response_text)} chars)")

            # Check for edge cases where structured outputs might not apply
            if response.stop_reason == "refusal":
                logger.warning("Claude refused the request - structured output may not be valid")
                raise ValueError(f"Request was refused by Claude: {raw_response_text}")

            if response.stop_reason == "max_tokens":
                logger.warning("Response truncated due to max_tokens - structured output may be incomplete")
                raise ValueError("Response truncated - increase max_tokens for complete output")

            # Parse JSON response - guaranteed valid by structured outputs
            parsed_response = json.loads(raw_response_text)
            corrected_sqls = parsed_response["corrected_sqls"]

            logger.info(f"✅ SQL-CORRECTION: Successfully corrected {len(corrected_sqls)} SQL statements")

            return corrected_sqls
            
        except Exception as e:
            error_msg = f"SQL error correction failed: {str(e)}"
            logger.error(error_msg)
            
            
            raise HTTPException(status_code=500, detail=error_msg)

    def optimize_sql(self, slow_sql: str, execution_time: Optional[float], timeout_threshold: int, investigation_context: Optional[str], client_ip: str = None, oracle_version: Optional[str] = None) -> Dict[str, str]:
        """Optimize slow or timed-out SQL query using focused LLM call"""
        logger.info(f"Optimizing slow SQL query (timeout threshold: {timeout_threshold}s)")

        # Use provided Oracle version or default
        if not oracle_version:
            oracle_version = "unknown"
            logger.warning("Oracle version not provided for SQL optimization")

        # Generate SQL optimization system prompt
        sql_optimization_system_prompt = self._generate_sql_optimization_system_prompt(oracle_version)

        # Build detailed SQL optimization prompt
        optimization_prompt = f"""Optimize this SQL query that exceeded the timeout threshold for Oracle database version {oracle_version}.

PERFORMANCE ISSUE:
- Timeout threshold: {timeout_threshold} seconds
- Execution time: {execution_time if execution_time else 'exceeded timeout before completion'} seconds
- Investigation context: {investigation_context if investigation_context else 'General database investigation'}

SLOW SQL QUERY:
{slow_sql}

OPTIMIZATION GOAL:
Reduce execution time from >{timeout_threshold}s to <10s while preserving the query intent.

Provide the optimized SQL query following the JSON format specified in the system prompt."""

        # Define JSON schema for structured outputs
        sql_optimization_schema = {
            "type": "object",
            "properties": {
                "optimized_sql": {
                    "type": "string",
                    "description": "The optimized SQL query that will run faster"
                },
                "optimization_applied": {
                    "type": "string",
                    "description": "Concise explanation of what optimizations were applied"
                },
                "expected_improvement": {
                    "type": "string",
                    "description": "Expected performance improvement description"
                }
            },
            "required": ["optimized_sql", "optimization_applied", "expected_improvement"],
            "additionalProperties": False
        }

        try:
            original_model = "claude-sonnet-4-6"
            original_max_tokens = 2000

            messages = [
                {
                    "role": "user",
                    "content": optimization_prompt
                }
            ]

            logger.info("Sending SQL optimization request to Claude Sonnet 4.5 with structured outputs")

            # Use Claude Sonnet 4.5 with structured outputs for guaranteed schema compliance
            response = self.client.beta.messages.create(
                model=original_model,
                max_tokens=original_max_tokens,
                betas=["structured-outputs-2025-11-13"],
                system=sql_optimization_system_prompt,
                messages=messages,
                output_format={
                    "type": "json_schema",
                    "schema": sql_optimization_schema
                }
            )

            raw_response_text = response.content[0].text
            logger.info(f"✅ SQL-OPTIMIZATION: Received response ({len(raw_response_text)} chars)")

            # Check for edge cases where structured outputs might not apply
            if response.stop_reason == "refusal":
                logger.warning("Claude refused the request - structured output may not be valid")
                raise ValueError(f"Request was refused by Claude: {raw_response_text}")

            if response.stop_reason == "max_tokens":
                logger.warning("Response truncated due to max_tokens - structured output may be incomplete")
                raise ValueError("Response truncated - increase max_tokens for complete output")

            # Parse JSON response - guaranteed valid by structured outputs
            parsed_response = json.loads(raw_response_text)

            logger.info(f"✅ SQL-OPTIMIZATION: Successfully optimized SQL query")
            logger.info(f"Optimization applied: {parsed_response['optimization_applied']}")

            return parsed_response

        except Exception as e:
            error_msg = f"SQL optimization failed: {str(e)}"
            logger.error(error_msg)

            raise HTTPException(status_code=500, detail=error_msg)

    def _validate_and_enforce_rownum(self, sql_queries: List[str], max_rownum: int = 30) -> tuple[List[str], List[str]]:
        """
        Validate SQL queries for ROWNUM limits and auto-inject if missing.

        Args:
            sql_queries: List of SQL query strings
            max_rownum: Maximum ROWNUM allowed (default: 30)

        Returns:
            tuple: (validated_queries, warnings) - List of queries with ROWNUM enforced and list of warnings
        """
        validated_queries = []
        warnings = []

        for i, query in enumerate(sql_queries, 1):
            if not query or not isinstance(query, str):
                validated_queries.append(query)
                continue

            # Clean and normalize SQL
            sql_clean = query.strip()
            sql_upper = sql_clean.upper()

            # Only process SELECT statements
            if not sql_upper.startswith('SELECT'):
                validated_queries.append(query)
                continue

            # Check if already has ROWNUM limit
            if 'ROWNUM' in sql_upper:
                validated_queries.append(query)
                continue

            # Check if it's a complex query with WITH clause - skip auto-injection
            if sql_upper.startswith('WITH '):
                warnings.append(f"Query {i}: WITH clause detected, ROWNUM enforcement skipped. Please add ROWNUM manually.")
                validated_queries.append(query)
                continue

            # Auto-inject ROWNUM limit by wrapping the query
            limited_sql = f"SELECT * FROM ({sql_clean}) WHERE ROWNUM <= {max_rownum}"
            validated_queries.append(limited_sql)
            warnings.append(f"Query {i}: Auto-enforced ROWNUM <= {max_rownum} to protect database performance")
            logger.warning(f"ROWNUM auto-injected for query {i}")

        return validated_queries, warnings

    def process_query(self, input_type: str, content: Union[str, dict, Any], session_history: Optional[List[dict]] = None, investigation_memory: Optional[dict] = None, client_ip: str = None, oracle_version: Optional[str] = None) -> str:
        logger.info(f"Processing {input_type}: {str(content)[:100]}...")
        logger.info(f"Investigation memory provided: {bool(investigation_memory)}")
        logger.info(f"Legacy session history provided: {len(session_history) if session_history else 0} entries")
        
        messages = []
        
        # Build structured JSON input for LLM
        llm_input_data = {}
        
        # Add investigation memory from summarization (if available and has observations)
        if investigation_memory and investigation_memory.get("observations"):
            # Check if observations is already a double array or single array
            observations = investigation_memory["observations"]
            if observations and isinstance(observations[0], list):
                # Already double array format [[batch1], [batch2], ...]
                llm_input_data["investigation_memory"] = observations
                total_obs = sum(len(batch) for batch in observations)
                logger.info(f"✅ BACKEND: Added investigation_memory with {len(observations)} batches ({total_obs} total observations)")
            else:
                # Single array format - convert to double array
                llm_input_data["investigation_memory"] = [observations]
                logger.info(f"✅ BACKEND: Converted single array to double array format ({len(observations)} observations)")
        
        # Add current user request context if provided
        
        # Add initial user input (get original request if available)
        if investigation_memory and investigation_memory.get("original_request"):
            llm_input_data["user_input"] = investigation_memory["original_request"]
            logger.info(f"✅ BACKEND: Using original user request: {investigation_memory['original_request']}")
        else:
            # Fallback to current content for initial user input
            if input_type == "user":
                llm_input_data["user_input"] = str(content)
            else:
                llm_input_data["user_input"] = "Continue analysis"
            logger.info(f"✅ BACKEND: Using current input as user_input")
        
        # Add conclusion summaries for context if available
        if investigation_memory and investigation_memory.get("conclusion_summaries"):
            conclusion_summaries = investigation_memory["conclusion_summaries"]
            llm_input_data["conclusion_summaries"] = conclusion_summaries
            logger.info(f"✅ BACKEND: Including {len(conclusion_summaries)} past conclusion summaries for analysis context")

        # Create clean JSON message for LLM
        json_message = json.dumps(llm_input_data, indent=2)
        messages.append({
            "role": "user",
            "content": json_message
        })
        
        logger.info(f"🔍 BACKEND: Sent structured JSON to LLM ({len(json_message)} chars)")
        logger.info(f"🔍 BACKEND: Request type: {input_type}, has memory: {bool(investigation_memory)}")

        try:
            logger.info("Sending request to Claude API")
            
            # Log clean INPUT JSON in DEV mode (user-focused)
            if IS_DEV_MODE:
                # Truncate content if it's too long for logging
                display_content = content
                if isinstance(content, dict):
                    display_content = {k: (v if len(str(v)) < 200 else str(v)[:200] + "...") for k, v in content.items()}
                elif isinstance(content, str) and len(content) > 200:
                    display_content = content[:200] + "..."
                
                clean_input = {
                    "type": input_type,
                    "content": display_content,
                    "session_history_count": len(session_history) if session_history else 0
                }
                logger.debug("=" * 60)
                logger.debug("INPUT JSON:")
                logger.debug(json.dumps(clean_input, indent=2))
                logger.debug("=" * 60)
            
            # Configure max_tokens from environment or use default
            max_output_tokens = int(os.getenv("MAX_OUTPUT_TOKENS", "5000"))

            # Generate dynamic system prompt for this request
            dynamic_system_prompt = self._generate_dynamic_system_prompt(oracle_version)

            # Define JSON schema for structured outputs
            analyze_schema = {
                "type": "object",
                "properties": {
                    "content": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Array of SQL queries to execute, or empty array [] if ready for conclusion"
                    },
                    "next_step": {
                        "type": "string",
                        "enum": ["sql_execute", "conclusion"],
                        "description": "Next action: sql_execute for investigation, conclusion when ready"
                    },
                    "metadata": {
                        "type": "object",
                        "properties": {
                            "explanation": {
                                "type": "string",
                                "description": "Why these queries or why ready for conclusion"
                            }
                        },
                        "required": ["explanation"],
                        "additionalProperties": False
                    }
                },
                "required": ["content", "next_step", "metadata"],
                "additionalProperties": False
            }

            # Store original API call parameters
            original_model = "claude-sonnet-4-6"
            original_temperature = 0.1

            logger.info("Sending request to Claude API with structured outputs")

            # Use Claude Sonnet 4.5 with structured outputs for guaranteed schema compliance
            response = self.client.beta.messages.create(
                model=original_model,
                max_tokens=max_output_tokens,
                temperature=original_temperature,
                betas=["structured-outputs-2025-11-13"],
                system=dynamic_system_prompt,
                messages=messages,
                output_format={
                    "type": "json_schema",
                    "schema": analyze_schema
                }
            )
            
            raw_response_text = response.content[0].text
            logger.info(f"✅ ANALYZE: Received response ({len(raw_response_text)} chars)")

            # Check for edge cases where structured outputs might not apply
            if response.stop_reason == "refusal":
                logger.warning("Claude refused the request - structured output may not be valid")
                raise ValueError(f"Request was refused by Claude: {raw_response_text}")

            if response.stop_reason == "max_tokens":
                logger.warning("Response truncated due to max_tokens - structured output may be incomplete")
                raise ValueError("Response truncated - increase MAX_OUTPUT_TOKENS for complete output")

            # Parse JSON response - guaranteed valid by structured outputs
            parsed_response = json.loads(raw_response_text)

            # Validate and enforce ROWNUM limits on SQL queries
            if parsed_response.get("next_step") == "sql_execute" and parsed_response.get("content"):
                sql_queries = parsed_response["content"]
                if isinstance(sql_queries, list) and sql_queries:
                    validated_queries, warnings = self._validate_and_enforce_rownum(sql_queries, max_rownum=SQL_MAX_ROWNUM)

                    # Update the response with validated queries
                    parsed_response["content"] = validated_queries

                    # Log warnings if any (don't show to user)
                    if warnings:
                        logger.warning(f"ROWNUM enforcement warnings: {warnings}")

            # Log clean OUTPUT JSON in DEV mode (user-focused)
            if IS_DEV_MODE:
                clean_output = {
                    "parsed_response": parsed_response,
                    "usage": {
                        "input_tokens": response.usage.input_tokens,
                        "output_tokens": response.usage.output_tokens
                    }
                }
                logger.debug("OUTPUT DEBUG:")
                logger.debug(json.dumps(clean_output, indent=2))
                logger.debug("=" * 60)

            # Convert back to JSON string for return value
            result = json.dumps(parsed_response)
            logger.info(f"✅ ANALYZE: Parsed valid JSON response with next_step={parsed_response['next_step']}")
            

            
            
            return result
            
        except Exception as e:
            error_msg = f"Claude API error: {str(e)}"
            logger.error(error_msg)
            
            
            raise HTTPException(status_code=500, detail="AI service temporarily unavailable. Please try again later.")

# Load backend version once at startup
BACKEND_VERSION = None

def load_backend_version():
    """Load backend version from VERSION file once at startup"""
    try:
        # Try /app/VERSION first (Docker container)
        version_file = Path("/app/VERSION")
        if version_file.exists():
            return version_file.read_text().strip()
    except Exception:
        pass
    
    try:
        # Try local VERSION file in backend directory
        version_file = Path("VERSION")
        if version_file.exists():
            return version_file.read_text().strip()
    except Exception:
        pass
    
    try:
        # Try parent directory as fallback
        version_file = Path("../VERSION")
        if version_file.exists():
            return version_file.read_text().strip()
    except Exception:
        pass
    
    return "unknown"

# Initialize version at module load
def _initialize_backend_version():
    global BACKEND_VERSION
    BACKEND_VERSION = load_backend_version()
    logger.info(f"Backend version loaded: {BACKEND_VERSION}")

# Initialize backend version
_initialize_backend_version()

try:
    backend = CopsitBackend()
    logger.info("Backend initialized successfully")
except Exception as e:
    logger.error(f"Failed to initialize backend: {str(e)}")
    backend = None

def get_backend_version():
    """Get cached backend version"""
    return BACKEND_VERSION

@app.get("/")
async def root():
    return {"message": "Copsit Oracle DBA Assistant Backend"}

@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "version": get_backend_version()
    }

@app.get("/download/copsit-linux")
async def download_linux_client(request: Request):
    """Download the Linux copsit client executable"""
    # Get client info for logging
    client_ip = get_real_client_ip(request)
    
    client_filename = "copsit"
    client_path = Path("/app/dist/copsit")
    nginx_internal_path = "/internal/copsit-linux"
    
    if not client_path.exists():
        logger.error(f"Linux client executable not found at {client_path}")
        raise HTTPException(status_code=404, detail="Linux client executable not available. Please contact support.")
    
    file_size = client_path.stat().st_size
    logger.info(f"Linux client download from {client_ip}: {client_path} ({file_size} bytes)")
    
    
    # Use X-Accel-Redirect to let NGINX serve the file directly
    from fastapi import Response
    
    response = Response(status_code=200)
    response.headers["X-Accel-Redirect"] = nginx_internal_path
    response.headers["Content-Disposition"] = f"attachment; filename={client_filename}"
    response.headers["Content-Type"] = "application/octet-stream"
    # Don't set Content-Length - NGINX will handle it
    response.headers["Cache-Control"] = "public, max-age=3600"
    
    return response

@app.get("/download/copsit-windows")
async def download_windows_client(request: Request):
    """Download the Windows copsit client as ZIP file"""
    # Get client info for logging
    client_ip = get_real_client_ip(request)
    
    client_filename = "copsit-windows.zip"
    client_path = Path("/app/dist/copsit-windows.zip")
    nginx_internal_path = "/internal/copsit-windows"
    
    if not client_path.exists():
        logger.error(f"Windows client ZIP not found at {client_path}")
        raise HTTPException(status_code=404, detail="Windows client ZIP not available. Please contact support.")
    
    file_size = client_path.stat().st_size
    logger.info(f"Windows client download from {client_ip}: {client_path} ({file_size} bytes)")
    
    
    # Use X-Accel-Redirect to let NGINX serve the file directly
    from fastapi import Response
    
    response = Response(status_code=200)
    response.headers["X-Accel-Redirect"] = nginx_internal_path
    response.headers["Content-Disposition"] = f"attachment; filename={client_filename}"
    response.headers["Content-Type"] = "application/zip"
    # Don't set Content-Length - NGINX will handle it
    response.headers["Cache-Control"] = "public, max-age=3600"
    
    return response

# Legacy route redirect for backward compatibility
@app.get("/download/copsit")
async def download_client_legacy(request: Request):
    """Legacy download route - redirects to Linux client"""
    return await download_linux_client(request)

def check_version_compatibility(client_version: Optional[str]) -> bool:
    """Check if client version is compatible with backend version"""
    if not client_version:
        return True  # Allow requests without version for backward compatibility
    
    backend_version = get_backend_version()
    if backend_version == "unknown":
        return True  # Allow when backend version unknown
    
    try:
        # Simple version compatibility check (major.minor)
        client_major_minor = ".".join(client_version.split(".")[:2])
        backend_major_minor = ".".join(backend_version.split(".")[:2])
        
        return client_major_minor == backend_major_minor
    except Exception:
        return True  # Allow on parsing errors

@app.post("/analyze", response_model=QueryResponse)
async def analyze_endpoint(request: QueryRequest, http_request: Request):
    if backend is None:
        logger.error("Backend not initialized - check ANTHROPIC_API_KEY")
        raise HTTPException(status_code=500, detail="Backend not initialized. Check ANTHROPIC_API_KEY environment variable.")
    
    try:
        # Check version compatibility
        if not check_version_compatibility(request.client_version):
            backend_version = get_backend_version()
            logger.warning(f"Version incompatibility: client={request.client_version}, backend={backend_version}")
            raise HTTPException(
                status_code=426,  # Upgrade Required
                detail={
                    "message": "Client version is incompatible with backend version",
                    "client_version": request.client_version,
                    "backend_version": backend_version,
                    "required_version": backend_version
                }
            )
        
        # Get real client IP
        client_ip = get_real_client_ip(http_request)
        logger.info(f"Received {request.type} request from {client_ip} (v{request.client_version}): {str(request.content)[:50]}...")
        
        # Log clean endpoint request in DEV mode
        if IS_DEV_MODE:
            endpoint_request_data = {
                "type": request.type,
                "content": request.content,
                "session_history_count": len(request.session_history) if request.session_history else 0,
                "client_ip": client_ip,
                "client_version": request.client_version
            }
            logger.debug("=" * 60)
            logger.debug("ENDPOINT REQUEST:")
            logger.debug(json.dumps(endpoint_request_data, indent=2, default=str))
            logger.debug("=" * 60)
        
        response = backend.process_query(request.type, request.content, request.session_history, request.investigation_memory, client_ip, request.oracle_version)
        
        # Log clean endpoint response in DEV mode
        if IS_DEV_MODE:
            endpoint_response_data = {
                "response": response,
                "response_length": len(response)
            }
            
            # Try to parse LLM response for better readability
            try:
                parsed_response = json.loads(response)
                endpoint_response_data["parsed_response"] = parsed_response
            except json.JSONDecodeError:
                endpoint_response_data["parse_error"] = "Response is not valid JSON"
            
            logger.debug("ENDPOINT RESPONSE:")
            logger.debug(json.dumps(endpoint_response_data, indent=2))
            logger.debug("=" * 60)
        
        return QueryResponse(response=response)
    except HTTPException:
        raise
    except Exception as e:
        error_msg = f"Unexpected error in query endpoint: {str(e)}"
        logger.error(error_msg)
        
        
        raise HTTPException(status_code=500, detail="Service temporarily unavailable. Please try again later.")

@app.post("/summarize", response_model=SummarizeResponse)
async def summarize_endpoint(request: SummarizeRequest, http_request: Request):
    """Dedicated endpoint for summarizing SQL results using Claude Haiku"""
    if backend is None:
        logger.error("Backend not initialized - check ANTHROPIC_API_KEY")
        raise HTTPException(status_code=500, detail="Backend not initialized. Check ANTHROPIC_API_KEY environment variable.")
    
    try:
        # Get real client IP
        client_ip = get_real_client_ip(http_request)
        logger.info(f"Received summarization request from {client_ip} (v{request.client_version}): {len(request.sql_results)} results")
        
        # Log clean endpoint request in DEV mode
        if IS_DEV_MODE:
            endpoint_request_data = {
                "sql_results_count": len(request.sql_results),
                "initial_user_request": request.initial_user_request,
                "current_hypotheses": request.current_hypotheses,
                "client_ip": client_ip,
                "client_version": request.client_version
            }
            logger.debug("=" * 60)
            logger.debug("SUMMARIZE ENDPOINT REQUEST:")
            logger.debug(json.dumps(endpoint_request_data, indent=2, default=str))
            logger.debug("=" * 60)
        
        # Summarize the SQL results
        observations = backend.summarize_sql_results(
            sql_results=request.sql_results,
            initial_user_request=request.initial_user_request,
            current_hypotheses=request.current_hypotheses,
            client_ip=client_ip,
            oracle_version=request.oracle_version
        )
        
        # Log clean endpoint response in DEV mode
        if IS_DEV_MODE:
            endpoint_response_data = {
                "content_array": observations,
                "content_count": len(observations)
            }
            logger.debug("SUMMARIZE ENDPOINT RESPONSE:")
            logger.debug(json.dumps(endpoint_response_data, indent=2, default=str))
            logger.debug("=" * 60)
        
        return SummarizeResponse(content=observations)
        
    except HTTPException:
        raise
    except Exception as e:
        error_msg = f"Unexpected error in summarize endpoint: {str(e)}"
        logger.error(error_msg)
        
        
        raise HTTPException(status_code=500, detail="Summarization service temporarily unavailable. Please try again later.")

@app.post("/conclude", response_model=ConcludeResponse)
async def conclude_endpoint(request: QueryRequest, http_request: Request):
    """Dedicated endpoint for final conclusions using Claude Sonnet 4.5"""
    if backend is None:
        logger.error("Backend not initialized - check ANTHROPIC_API_KEY")
        raise HTTPException(status_code=500, detail="Backend not initialized. Check ANTHROPIC_API_KEY environment variable.")
    
    try:
        # Get real client IP
        client_ip = get_real_client_ip(http_request)
        logger.info(f"Received conclusion request from {client_ip} (v{request.client_version})")
        
        # Log clean endpoint request in DEV mode
        if IS_DEV_MODE:
            endpoint_request_data = {
                "type": request.type,
                "content": request.content,
                "session_history_count": len(request.session_history) if request.session_history else 0,
                "investigation_memory_count": len(request.investigation_memory.get("observations", [])) if request.investigation_memory else 0,
                "client_ip": client_ip,
                "client_version": request.client_version
            }
            logger.debug("=" * 60)
            logger.debug("CONCLUDE ENDPOINT REQUEST:")
            logger.debug(json.dumps(endpoint_request_data, indent=2, default=str))
            logger.debug("=" * 60)
        
        # Process conclusion request
        conclusion, summary, next_steps = backend.process_conclusion(request.type, request.content, request.session_history, request.investigation_memory, client_ip, request.oracle_version)

        # Log clean endpoint response in DEV mode
        if IS_DEV_MODE:
            endpoint_response_data = {
                "conclusion_length": len(conclusion),
                "summary_length": len(summary),
                "next_steps_count": len(next_steps),
                "conclusion_preview": conclusion[:200] + "..." if len(conclusion) > 200 else conclusion,
                "summary_preview": summary,
                "next_steps": next_steps
            }
            logger.debug("CONCLUDE ENDPOINT RESPONSE:")
            logger.debug(json.dumps(endpoint_response_data, indent=2))
            logger.debug("=" * 60)

        return ConcludeResponse(
            response=conclusion,
            summary=summary,
            next_steps=next_steps
        )
        
    except HTTPException:
        raise
    except Exception as e:
        error_msg = f"Unexpected error in conclude endpoint: {str(e)}"
        logger.error(error_msg)
        
        
        raise HTTPException(status_code=500, detail="Conclusion service temporarily unavailable. Please try again later.")

@app.post("/sql-error-correction", response_model=SQLErrorCorrectionResponse)
async def sql_error_correction_endpoint(request: SQLErrorCorrectionRequest, http_request: Request):
    """Dedicated endpoint for correcting SQL syntax errors"""
    if backend is None:
        logger.error("Backend not initialized - check ANTHROPIC_API_KEY")
        raise HTTPException(status_code=500, detail="Backend not initialized. Check ANTHROPIC_API_KEY environment variable.")
    
    try:
        # Get real client IP
        client_ip = get_real_client_ip(http_request)
        logger.info(f"Received SQL error correction request from {client_ip} (v{request.client_version}): {len(request.failed_sqls)} errors")
        
        # Log clean endpoint request in DEV mode
        if IS_DEV_MODE:
            endpoint_request_data = {
                "failed_sqls_count": len(request.failed_sqls),
                "failed_sqls": request.failed_sqls,
                "client_ip": client_ip,
                "client_version": request.client_version
            }
            logger.debug("=" * 60)
            logger.debug("SQL ERROR CORRECTION ENDPOINT REQUEST:")
            logger.debug(json.dumps(endpoint_request_data, indent=2, default=str))
            logger.debug("=" * 60)
        
        # Correct the SQL errors
        corrected_sqls = backend.correct_sql_errors(
            failed_sqls=request.failed_sqls,
            client_ip=client_ip,
            oracle_version=request.oracle_version
        )
        
        # Log clean endpoint response in DEV mode
        if IS_DEV_MODE:
            endpoint_response_data = {
                "corrected_sqls": corrected_sqls,
                "corrected_count": len(corrected_sqls)
            }
            logger.debug("SQL ERROR CORRECTION ENDPOINT RESPONSE:")
            logger.debug(json.dumps(endpoint_response_data, indent=2))
            logger.debug("=" * 60)
        
        return SQLErrorCorrectionResponse(corrected_sqls=corrected_sqls)
        
    except HTTPException:
        raise
    except Exception as e:
        error_msg = f"Unexpected error in SQL error correction endpoint: {str(e)}"
        logger.error(error_msg)
        
        
        raise HTTPException(status_code=500, detail="SQL error correction service temporarily unavailable. Please try again later.")

@app.post("/sql-optimization", response_model=SQLOptimizationResponse)
async def sql_optimization_endpoint(request: SQLOptimizationRequest, http_request: Request):
    """Dedicated endpoint for optimizing slow or timed-out SQL queries"""
    if backend is None:
        logger.error("Backend not initialized - check ANTHROPIC_API_KEY")
        raise HTTPException(status_code=500, detail="Backend not initialized. Check ANTHROPIC_API_KEY environment variable.")

    try:
        # Get real client IP
        client_ip = get_real_client_ip(http_request)
        logger.info(f"Received SQL optimization request from {client_ip} (v{request.client_version}): timeout threshold={request.timeout_threshold}s")

        # Log clean endpoint request in DEV mode
        if IS_DEV_MODE:
            endpoint_request_data = {
                "slow_sql": request.slow_sql[:200] + "..." if len(request.slow_sql) > 200 else request.slow_sql,
                "execution_time": request.execution_time,
                "timeout_threshold": request.timeout_threshold,
                "error_type": request.error_type,
                "investigation_context": request.investigation_context,
                "client_ip": client_ip,
                "client_version": request.client_version
            }
            logger.debug("=" * 60)
            logger.debug("SQL OPTIMIZATION ENDPOINT REQUEST:")
            logger.debug(json.dumps(endpoint_request_data, indent=2, default=str))
            logger.debug("=" * 60)

        # Optimize the SQL query
        optimization_result = backend.optimize_sql(
            slow_sql=request.slow_sql,
            execution_time=request.execution_time,
            timeout_threshold=request.timeout_threshold,
            investigation_context=request.investigation_context,
            client_ip=client_ip,
            oracle_version=request.oracle_version
        )

        # Log clean endpoint response in DEV mode
        if IS_DEV_MODE:
            endpoint_response_data = {
                "optimized_sql": optimization_result["optimized_sql"][:200] + "..." if len(optimization_result["optimized_sql"]) > 200 else optimization_result["optimized_sql"],
                "optimization_applied": optimization_result["optimization_applied"],
                "expected_improvement": optimization_result["expected_improvement"]
            }
            logger.debug("SQL OPTIMIZATION ENDPOINT RESPONSE:")
            logger.debug(json.dumps(endpoint_response_data, indent=2))
            logger.debug("=" * 60)

        return SQLOptimizationResponse(
            optimized_sql=optimization_result["optimized_sql"],
            optimization_applied=optimization_result["optimization_applied"],
            expected_improvement=optimization_result["expected_improvement"]
        )

    except HTTPException:
        raise
    except Exception as e:
        error_msg = f"Unexpected error in SQL optimization endpoint: {str(e)}"
        logger.error(error_msg)

        raise HTTPException(status_code=500, detail="SQL optimization service temporarily unavailable. Please try again later.")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)