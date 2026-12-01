#!/usr/bin/env python3

import argparse
import sys
import os
import json
import xml.etree.ElementTree as ET
import re
from pathlib import Path
from datetime import datetime
import requests
import oracledb
from prompt_toolkit import prompt
from prompt_toolkit.history import FileHistory
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.completion import Completer, Completion
from rich.console import Console
from rich.table import Table
from rich import print as rprint
from rich.markdown import Markdown
import decimal
import threading
import time
import signal
import concurrent.futures
from typing import List, Dict

# Global constants
VERSION = "__VERSION_PLACEHOLDER__"  # Will be replaced during build
COPSIT_SUPPORT_EMAIL = "support@copsit.com"
COPSIT_WEBSITE = "https://dba.copsit.com"

# LLM timeout configuration (in seconds)
LLM_TIMEOUT = int(os.getenv("LLM_TIMEOUT", "300"))  # Default 5 minutes

def get_version():
    """Get current client version, fallback to VERSION file if placeholder"""
    version = VERSION
    if version == "__VERSION_PLACEHOLDER__":
        try:
            # Try current working directory first (for development)
            version_file = Path("VERSION")
            if version_file.exists():
                version = version_file.read_text().strip()
            else:
                # Try relative to script location (for packaged builds)
                version_file = Path(__file__).parent / "VERSION"
                if version_file.exists():
                    version = version_file.read_text().strip()
                else:
                    version = "unknown"
        except:
            version = "unknown"
    return version

class ConversationCancelled(Exception):
    """Exception raised when user cancels current conversation with Ctrl+C"""
    pass

def convert_to_json_serializable(obj):
    """Convert database objects to JSON serializable format"""
    if isinstance(obj, datetime):
        return obj.isoformat()
    elif isinstance(obj, decimal.Decimal):
        return float(obj)
    elif hasattr(obj, 'read'):  # CLOB/BLOB handling
        return str(obj.read())
    elif obj is None:
        return None
    else:
        return str(obj)

class Spinner:
    """Animated spinner for showing loading status"""

    def __init__(self, message="Working", console=None):
        self.message = message
        self.console = console or Console()
        self.spinner_chars = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
        self.running = False
        self.thread = None

    def _animate(self):
        """Internal animation loop"""
        idx = 0
        while self.running:
            char = self.spinner_chars[idx % len(self.spinner_chars)]
            # Clear line and print spinner
            print(f"\r{char} {self.message}...", end="", flush=True)
            idx += 1
            time.sleep(0.1)
        # Clear the spinner line when done
        print("\r" + " " * (len(self.message) + 10) + "\r", end="", flush=True)

    def start(self):
        """Start the spinner animation"""
        if not self.running:
            self.running = True
            self.thread = threading.Thread(target=self._animate, daemon=True)
            self.thread.start()

    def stop(self):
        """Stop the spinner animation"""
        if self.running:
            self.running = False
            if self.thread:
                self.thread.join(timeout=0.2)

    def __enter__(self):
        """Context manager entry"""
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit"""
        self.stop()


class ProgressSpinner:
    """Enhanced spinner with progress timer and cancellation support"""

    def __init__(self, message="Working", max_seconds=30, sql_preview=None, console=None):
        self.message = message
        self.max_seconds = max_seconds
        self.sql_preview = sql_preview
        self.console = console or Console()
        self.spinner_chars = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
        self.running = False
        self.cancelled = False
        self.thread = None
        self.start_time = None

    def _animate(self):
        """Internal animation loop with timer"""
        idx = 0
        self.start_time = time.time()

        while self.running:
            elapsed = int(time.time() - self.start_time)
            char = self.spinner_chars[idx % len(self.spinner_chars)]

            # Build progress message
            if self.sql_preview:
                # Truncate SQL preview to 60 chars
                preview = self.sql_preview[:60] + "..." if len(self.sql_preview) > 60 else self.sql_preview
                msg = f"{char} {self.message}: {preview} ({elapsed}s / max {self.max_seconds}s) [Press Ctrl+C to cancel]"
            else:
                msg = f"{char} {self.message}... ({elapsed}s / max {self.max_seconds}s) [Press Ctrl+C to cancel]"

            # Clear line and print progress
            print(f"\r{msg}", end="", flush=True)
            idx += 1
            time.sleep(0.1)

        # Clear the spinner line when done
        print("\r" + " " * 150 + "\r", end="", flush=True)

    def start(self):
        """Start the progress spinner"""
        if not self.running:
            self.running = True
            self.thread = threading.Thread(target=self._animate, daemon=True)
            self.thread.start()

    def stop(self):
        """Stop the progress spinner"""
        if self.running:
            self.running = False
            if self.thread:
                self.thread.join(timeout=0.2)

    def cancel(self):
        """Mark as cancelled"""
        self.cancelled = True
        self.stop()

    def __enter__(self):
        """Context manager entry"""
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit"""
        self.stop()

class SlashCommandCompleter(Completer):
    """Custom completer for slash commands"""

    def __init__(self):
        self.commands = [
            ('/memory', 'Show investigation memory and context')
        ]

    def get_completions(self, document, complete_event):
        """Generate completions for slash commands"""
        text = document.text_before_cursor

        # Only complete if we're at the start of the line and typing a slash command
        if text.startswith('/'):
            word = text
            for cmd, description in self.commands:
                if cmd.startswith(word):
                    yield Completion(
                        cmd,
                        start_position=-len(word),
                        display=cmd,
                        display_meta=description
                    )

class CopsitClient:
    def __init__(self):
        self.connected = False
        self.backend_url = os.getenv("COPSIT_BACKEND_URL", "https://app.copsit.com")
        self.copsit_dir = Path.home() / ".copsit"

        # Client version info
        self.client_version = get_version()
        self.backend_version = None
        self.version_compatible = None

        # Silent mode flag (non-interactive execution)
        self.silent_mode = False

        # Ensure directories exist before setting up history
        self._ensure_copsit_dirs()

        self.history = FileHistory(self.copsit_dir / "history.txt")
        self.console = Console()

        # Oracle connection details
        self.oracle_connection = None
        self.connection_string = None

        # Memory-based investigation tracking
        self.memory = {
            "original_request": None,
            "current_focus": None,
            "observations": [],
            "investigation_complete": False,
            "initial_user_request": "",
            "current_hypotheses": ""
        }
        
        # Persistent conclusion summaries (never flushed)
        self.conclusion_summaries = []

        # Last next steps from conclusion (temporary, cleared on new investigation)
        self.last_next_steps = []

        # Oracle version for backend
        self.oracle_version = None

        # SQL execution timeout configuration (configurable via environment)
        self.sql_timeout_seconds = int(os.getenv("SQL_TIMEOUT_SECONDS", "30"))
        
        # Legacy session history (deprecated, keeping for transition)
        self.session_history = []
        self.max_history_entries = 3
        
        # LLM context tracking (updated from LLM responses)  
        
        
        # Signal handling state
        self.in_conversation = False
        self.current_spinner = None
        self.shutdown_requested = False
        self.conversation_cancelled = False
        
        # Setup completion and key bindings
        self._setup_completion()
        
        # Setup signal handlers
        self._setup_signal_handlers()
    
    def _parse_json_response(self, json_string: str) -> dict:
        """Parse JSON response from backend and extract structured data"""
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
    
    def _setup_signal_handlers(self):
        """Setup signal handlers for graceful interruption"""
        def signal_handler(signum, frame):
            if self.in_conversation:
                # Cancel current conversation
                if self.current_spinner:
                    self.current_spinner.stop()
                    self.current_spinner = None
                # Signal cancellation to conversation methods
                self.conversation_cancelled = True
                # Don't print or flush memory here - let the exception handler do it
                # to avoid corrupting terminal state during input()
            else:
                # Exit the program
                print("\n👋 Goodbye!")
                self.shutdown_requested = True
                if self.oracle_connection:
                    try:
                        self.oracle_connection.close()
                    except:
                        pass
                sys.exit(0)

        signal.signal(signal.SIGINT, signal_handler)
    
    def _setup_completion(self):
        """Setup key bindings for history suggestion completion and slash command completion"""
        # Create completer for slash commands
        self.command_completer = SlashCommandCompleter()

        # Create key bindings for Tab completion of history suggestions
        self.key_bindings = KeyBindings()

        @self.key_bindings.add('tab')
        def _(event):
            """Complete the current auto-suggestion on Tab"""
            suggestion = event.app.current_buffer.suggestion
            if suggestion:
                event.app.current_buffer.insert_text(suggestion.text)
    
    def _ensure_copsit_dirs(self):
        """Ensure .copsit directory and files exist"""
        try:
            self.copsit_dir.mkdir(exist_ok=True)
            
            # Ensure history file exists
            history_file = self.copsit_dir / "history.txt"
            if not history_file.exists():
                history_file.touch()
                
        except PermissionError:
            print(f"⚠️  Warning: Cannot create .copsit directory at {self.copsit_dir}")
            print("Command history will not be saved between sessions.")
        except Exception as e:
            print(f"⚠️  Warning: Error setting up .copsit directory: {e}")
            print("Command history will not be saved between sessions.")
    
    
    
    def connect_command(self, host, port, service, user, password=None):
        print(f"Connecting to Oracle: {user}@{host}:{port}/{service}")

        # If password not provided, prompt for it
        if password is None:
            try:
                password = prompt("Oracle password: ", is_password=True)
            except KeyboardInterrupt:
                print("\n👋 Connection cancelled.")
                return False
            except EOFError:
                print("\n👋 Connection cancelled.")
                return False
        
        try:
            # Create connection string
            self.connection_string = f"{user}/{password}@{host}:{port}/{service}"
            
            # Try thin client first
            print("🔄 Attempting connection with thin client...")
            try:
                self.oracle_connection = oracledb.connect(
                    user=user,
                    password=password,
                    host=host,
                    port=port,
                    service_name=service
                )
                print("✅ Connected successfully with thin client")
                self.connected = True
                
            except Exception as thin_error:
                # Check for DPY-3010 error (Oracle version too low)
                if "DPY-3010" in str(thin_error):
                    print("⚠️  Oracle version requires thick client mode")
                    print("🔄 Switching to thick client...")
                    
                    # Initialize thick client with environment variables
                    lib_dir = os.getenv("ORACLE_CLIENT_LIB_DIR")
                    config_dir = os.getenv("TNS_ADMIN")
                    
                    kwargs = {}
                    if lib_dir:
                        kwargs["lib_dir"] = lib_dir
                        print(f"📁 Using Oracle library directory: {lib_dir}")
                    if config_dir:
                        kwargs["config_dir"] = config_dir
                        print(f"📁 Using Oracle config directory: {config_dir}")
                    
                    try:
                        # Initialize thick client
                        oracledb.init_oracle_client(**kwargs)
                        print("✅ Thick client initialized")
                        
                        # Try connection with thick client
                        self.oracle_connection = oracledb.connect(
                            user=user,
                            password=password,
                            host=host,
                            port=port,
                            service_name=service
                        )
                        print("✅ Connected successfully with thick client")
                        self.connected = True
                        
                    except Exception as thick_error:
                        print(f"❌ Thick client connection failed: {thick_error}")
                        if not lib_dir:
                            print("💡 Try setting ORACLE_CLIENT_LIB_DIR environment variable")
                            print("   Example: export ORACLE_CLIENT_LIB_DIR=/opt/oracle/instantclient")
                        raise thick_error
                else:
                    # Not a version issue, re-raise original error
                    print(f"❌ Connection failed: {thin_error}")
                    raise thin_error
            
            # Test query to verify connection
            cursor = self.oracle_connection.cursor()
            cursor.execute("SELECT 'Connection OK' as status FROM dual")
            result = cursor.fetchone()
            cursor.close()
            print(f"Connection test: {result[0]}")
            
            # Get Oracle version for backend
            self._get_oracle_version()
            
            return True
            
        except Exception as e:
            print(f"❌ Failed to connect to Oracle: {e}")
            print(f"💌 Need help? Contact support: {COPSIT_SUPPORT_EMAIL}")
            self.connected = False
            self.oracle_connection = None
            return False
    
    def _get_oracle_version(self):
        """Query Oracle database version"""
        try:
            if not self.oracle_connection:
                return
            
            cursor = self.oracle_connection.cursor()
            cursor.execute("SELECT banner FROM v$version WHERE banner LIKE 'Oracle%'")
            result = cursor.fetchone()
            cursor.close()
            
            if result:
                self.oracle_version = result[0].strip()
                print(f"🔍 Oracle version detected: {self.oracle_version}")
            else:
                self.oracle_version = "unknown"
                print("⚠️  Could not determine Oracle version")
                
        except Exception as e:
            self.oracle_version = "unknown"
            print(f"⚠️  Error getting Oracle version: {e}")
    
    def _add_to_memory(self, entry_type, content):
        """Add entry to investigation memory"""
        if entry_type == "user" and not self.memory["original_request"]:
            # First user request becomes the original request
            self.memory["original_request"] = content
            
        elif entry_type == "observations":
            # Only clean JSON format from summarizer - no fallback
            # Ensure content field exists
            if isinstance(content, dict) and "content" in content:
                self.memory["observations"].append(content)
            else:
                # Convert to expected format
                self.memory["observations"].append({"content": str(content)})
    
    def _add_to_session_history(self, entry_type, content):
        """Legacy method for backward compatibility"""
        entry = {
            "type": entry_type,
            "content": content,
            "timestamp": datetime.now().isoformat()
        }
        
        self.session_history.append(entry)
        
        # Maintain sliding window - remove oldest if over limit
        if len(self.session_history) > self.max_history_entries:
            self.session_history.pop(0)
    
    def _get_memory_context(self) -> dict:
        """Generate memory context for LLM consumption"""
        return {
            "original_request": self.memory["original_request"],
            "current_focus": self.memory["current_focus"], 
            "observations": self.memory["observations"],
            "investigation_complete": self.memory["investigation_complete"],
            "conclusion_summaries": self.conclusion_summaries
        }
    
    def _enforce_rownum_limit(self, sql_statement, limit=30):
        """
        Automatically add ROWNUM <= limit to SELECT queries that don't already have row limiting
        
        Args:
            sql_statement: SQL query string
            limit: Maximum rows to return (default: 30)
            
        Returns:
            str: SQL with ROWNUM limit enforced
        """
        if not sql_statement or not isinstance(sql_statement, str):
            return sql_statement
            
        # Clean and normalize SQL
        sql_clean = sql_statement.strip()
        sql_upper = sql_clean.upper()
        
        # Only process SELECT statements
        if not sql_upper.startswith('SELECT'):
            return sql_statement
            
        # Check if already has ROWNUM limit
        if 'ROWNUM' in sql_upper:
            return sql_statement
            
        # Check if it's a simple SELECT that we can safely wrap
        # Avoid wrapping complex queries with WITH clauses, etc.
        if sql_upper.startswith('WITH '):
            return sql_statement
            
        # Add ROWNUM limit by wrapping the query
        limited_sql = f"SELECT * FROM ({sql_clean}) WHERE ROWNUM <= {limit}"
        return limited_sql
    
    def _confirm_sql_execution(self, queries, explanation=None):
        """
        Display SQL queries and ask for user confirmation before execution

        Args:
            queries: Single query string or list of query strings
            explanation: Optional explanation of why these queries are needed

        Returns:
            bool: True if user confirms, False otherwise
        """
        # Ensure queries is a list for uniform processing
        query_list = queries if isinstance(queries, list) else [queries]

        # Get terminal width for wrapping
        try:
            import shutil
            terminal_width = shutil.get_terminal_size().columns
        except:
            terminal_width = 80

        print("\n" + "="*60)
        print("🔍 SQL EXECUTION REQUEST")
        print("-" * 60)

        if len(query_list) == 1:
            print("The AI wants to execute this SQL query:")
        else:
            print(f"The AI wants to execute {len(query_list)} SQL queries:")

        # Display explanation if provided
        if explanation:
            print(f"\n💡 Why: {explanation}")

        print()
        
        for i, query in enumerate(query_list, 1):
            # Get first line of query and clean it
            first_line = query.strip().split('\n')[0].strip()
            
            # Wrap long queries to fit terminal
            if len(first_line) > terminal_width - 10:
                first_line = first_line[:terminal_width - 13] + "..."
            
            if len(query_list) > 1:
                print(f"  {i}. {first_line}")
            else:
                print(f"     {first_line}")
        
        print("\n" + "-" * 60)
        
        # Get user confirmation
        while True:
            try:
                response = input("Execute these SQL queries? ([y]/n): ").strip().lower()
                if response in ['y', 'yes'] or response == '':  # Empty response defaults to yes
                    return True
                elif response in ['n', 'no']:
                    return False
                else:
                    print("Please enter 'y' for yes, 'n' for no, or press Enter for yes.")
            except (KeyboardInterrupt, EOFError):
                # Ctrl+C during confirmation - just raise exception, let central handler do cleanup
                self.conversation_cancelled = True
                raise ConversationCancelled()
    
    def _flush_observation_memory(self):
        """Clear observation memory after user denies SQL execution
        
        Note: conclusion_summaries are NEVER flushed and persist across sessions (rolling window of 10)
        """
        print("\n🔄 Clearing investigation memory...")
        self.memory = {
            "original_request": "",
            "current_focus": "",
            "observations": [],
            "investigation_complete": False,
            "initial_user_request": "",
            "current_hypotheses": ""
        }
        # conclusion_summaries are intentionally NOT cleared here
        print("✅ Memory cleared. Ready for new investigation.")
        if self.conclusion_summaries:
            print(f"📝 Preserved {len(self.conclusion_summaries)} conclusion summaries from previous investigations")

    def _execute_sql(self, sql_statement, skip_confirmation=False, explanation=None):
        if not self.connected or not self.oracle_connection:
            return {
                "success": False,
                "error": "Not connected to Oracle database",
                "result_type": "error"
            }

        # Automatically enforce ROWNUM limit for safety
        sql_statement = self._enforce_rownum_limit(sql_statement)

        # Ask for confirmation unless explicitly skipped or in silent mode
        if not skip_confirmation and not self.silent_mode:
            # Check if conversation was cancelled before confirmation
            if self.conversation_cancelled:
                raise ConversationCancelled()

            user_confirmed = self._confirm_sql_execution(sql_statement, explanation=explanation)

            # Check if conversation was cancelled during or after confirmation
            if self.conversation_cancelled:
                raise ConversationCancelled()

            if not user_confirmed:
                # User denied execution - flush memory and return cancellation
                self._flush_observation_memory()
                return {
                    "success": False,
                    "error": "SQL execution cancelled by user",
                    "result_type": "cancelled"
                }
        
        try:
            cursor = self.oracle_connection.cursor()

            # Execute the SQL with progress spinner and timeout
            timeout_seconds = self.sql_timeout_seconds
            sql_preview = sql_statement.split('\n')[0]  # First line for preview
            spinner = ProgressSpinner("Executing SQL", max_seconds=timeout_seconds, sql_preview=sql_preview)
            self.current_spinner = spinner

            # Execute in thread with timeout
            execution_result = {"completed": False, "error": None}

            def execute_with_timeout():
                try:
                    cursor.execute(sql_statement)
                    execution_result["completed"] = True
                except Exception as e:
                    execution_result["error"] = str(e)

            exec_thread = threading.Thread(target=execute_with_timeout, daemon=True)

            try:
                with spinner:
                    exec_thread.start()
                    exec_thread.join(timeout=timeout_seconds)

                    if not execution_result["completed"] and execution_result["error"] is None:
                        # Timeout occurred
                        spinner.stop()
                        print(f"\n⏱️  Query timed out after {timeout_seconds}s")
                        print("🔄 This query took too long to execute.")
                        print("💡 The AI will generate an optimized version with better filters...")

                        # Close cursor and return timeout error
                        try:
                            cursor.close()
                        except:
                            pass

                        return {
                            "success": False,
                            "error": f"TIMEOUT: Query exceeded {timeout_seconds} second limit",
                            "result_type": "timeout",
                            "timeout_seconds": timeout_seconds
                        }

                    if execution_result["error"]:
                        # Execution error occurred
                        raise Exception(execution_result["error"])

            finally:
                self.current_spinner = None

            # Determine result type based on SQL statement
            sql_upper = sql_statement.upper().strip()
            
            if sql_upper.startswith('SELECT'):
                # Query - fetch results
                columns = [desc[0] for desc in cursor.description]
                rows = cursor.fetchall()
                cursor.close()
                
                # Convert rows to JSON serializable format
                serializable_rows = []
                for row in rows:
                    serializable_row = [convert_to_json_serializable(cell) for cell in row]
                    serializable_rows.append(serializable_row)
                
                return {
                    "success": True,
                    "result_type": "select",
                    "columns": columns,
                    "rows": serializable_rows,
                    "row_count": len(serializable_rows)
                }
                
            elif sql_upper.startswith(('INSERT', 'UPDATE', 'DELETE')):
                # DML - get row count
                row_count = cursor.rowcount
                self.oracle_connection.commit()
                cursor.close()
                
                return {
                    "success": True,
                    "result_type": "dml",
                    "row_count": row_count,
                    "message": f"{row_count} row(s) affected"
                }
                
            else:
                # DDL or other statements
                self.oracle_connection.commit()
                cursor.close()
                
                return {
                    "success": True,
                    "result_type": "ddl",
                    "message": "Statement executed successfully"
                }
                
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "result_type": "error"
            }

    def _optimize_timeout_query(self, slow_sql: str, timeout_seconds: int, investigation_context: str = None):
        """Call backend /sql-optimization endpoint to get optimized version of timed-out query"""
        try:
            print(f"\n🔄 Requesting AI to optimize slow query...")

            payload = {
                "slow_sql": slow_sql,
                "execution_time": None,  # Unknown since it timed out
                "timeout_threshold": timeout_seconds,
                "error_type": "timeout",
                "investigation_context": investigation_context or self.memory.get("original_request", "Database investigation"),
                "client_version": self.client_version,
                "oracle_version": self.oracle_version
            }

            response = requests.post(
                f"{self.backend_url}/sql-optimization",
                json=payload,
                timeout=30
            )

            if response.status_code == 200:
                result = response.json()
                return {
                    "success": True,
                    "optimized_sql": result["optimized_sql"],
                    "optimization_applied": result["optimization_applied"],
                    "expected_improvement": result["expected_improvement"]
                }
            else:
                print(f"❌ Optimization service error (HTTP {response.status_code})")
                return {"success": False, "error": f"HTTP {response.status_code}"}

        except Exception as e:
            print(f"❌ Failed to get optimization: {e}")
            return {"success": False, "error": str(e)}

    def _display_sql_results(self, sql_statement, sql_results):
        print("\n" + "="*80)
        print("🗃️  SQL EXECUTED")
        print("-" * 80)
        self.console.print(f"[bold cyan]SQL:[/bold cyan] {sql_statement}")
        print()
        
        if not sql_results["success"]:
            self.console.print(f"[bold red]❌ ERROR:[/bold red] {sql_results['error']}")

            # Handle timeout errors specially with automatic optimization
            if sql_results.get("result_type") == "timeout":
                timeout_seconds = sql_results.get("timeout_seconds", 30)

                # Get optimized version from AI
                optimization = self._optimize_timeout_query(
                    slow_sql=sql_statement,
                    timeout_seconds=timeout_seconds,
                    investigation_context=self.memory.get("original_request")
                )

                if optimization["success"]:
                    # Display before/after comparison
                    print("\n" + "="*80)
                    print("🔧 AI-OPTIMIZED QUERY")
                    print("-" * 80)

                    self.console.print("[bold yellow]ORIGINAL QUERY (timed out):[/bold yellow]")
                    self.console.print(f"[dim]{sql_statement}[/dim]")
                    print()

                    self.console.print("[bold green]OPTIMIZED QUERY:[/bold green]")
                    self.console.print(f"[cyan]{optimization['optimized_sql']}[/cyan]")
                    print()

                    self.console.print(f"[bold]Optimization Applied:[/bold] {optimization['optimization_applied']}")
                    self.console.print(f"[bold]Expected Improvement:[/bold] {optimization['expected_improvement']}")
                    print("="*80)

                    # Execute optimized query (confirmation handled by _execute_sql based on silent_mode)
                    print("\n🔄 Ready to execute optimized query")

                    optimized_results = self._execute_sql(optimization['optimized_sql'], skip_confirmation=False)

                    # Check if user cancelled during execution
                    if optimized_results.get("result_type") == "cancelled":
                        print("❌ Optimized query execution cancelled by user")
                        return sql_results

                    return self._display_sql_results(optimization['optimized_sql'], optimized_results)
                else:
                    print(f"❌ Could not optimize query: {optimization.get('error', 'Unknown error')}")
                    return sql_results
            else:
                # Non-timeout errors are handled by the parallel execution error correction system
                print("❌ SQL execution failed - will be handled by error correction system if part of parallel execution")

            return sql_results
        
        result_type = sql_results["result_type"]
        
        if result_type == "select":
            # Display table results
            columns = sql_results["columns"]
            rows = sql_results["rows"]
            row_count = sql_results["row_count"]
            
            if row_count == 0:
                self.console.print("[yellow]No rows returned[/yellow]")
            else:
                # Create rich table
                table = Table(show_header=True, header_style="bold magenta")
                
                # Add columns
                for col in columns:
                    table.add_column(col, style="cyan")
                
                # Add rows (convert all to strings and handle None)
                for row in rows:
                    table.add_row(*[str(val) if val is not None else "NULL" for val in row])
                
                self.console.print(f"\n[bold green]RESULTS ({row_count} rows):[/bold green]")
                self.console.print(table)
        
        elif result_type == "dml":
            self.console.print(f"[bold green]RESULT:[/bold green] {sql_results['message']}")
            
        elif result_type == "ddl":
            self.console.print(f"[bold green]RESULT:[/bold green] {sql_results['message']}")
        
        print("="*80)
        
        # Store SQL results in session history for LLM context
        if sql_results["success"] and result_type == "select":
            # Store full result set for LLM analysis
            sql_result_data = {
                "sql": sql_statement,
                "columns": sql_results["columns"],
                "rows": sql_results["rows"],
                "row_count": sql_results["row_count"]
            }
            self._add_to_session_history("sql_result", sql_result_data)
        elif sql_results["success"]:
            # Store DML/DDL results
            sql_result_data = {
                "sql": sql_statement,
                "result_type": result_type,
                "message": sql_results.get("message", "Statement executed successfully")
            }
            self._add_to_session_history("sql_result", sql_result_data)
        
        return sql_results
    
    def _execute_parallel_queries(self, queries: List[str], skip_confirmation=False, explanation=None) -> List[Dict]:
        """Execute multiple SQL queries in parallel"""
        if not self.connected or not self.oracle_connection:
            return [{
                "success": False,
                "error": "Not connected to Oracle database",
                "result_type": "error",
                "sql": query
            } for query in queries]

        # Ask for confirmation unless explicitly skipped or in silent mode
        if not skip_confirmation and not self.silent_mode:
            # Check if conversation was cancelled before confirmation
            if self.conversation_cancelled:
                raise ConversationCancelled()

            user_confirmed = self._confirm_sql_execution(queries, explanation=explanation)

            # Check if conversation was cancelled during or after confirmation
            if self.conversation_cancelled:
                raise ConversationCancelled()

            if not user_confirmed:
                # User denied execution - flush memory and return cancellation
                self._flush_observation_memory()
                return [{
                    "success": False,
                    "error": "SQL execution cancelled by user",
                    "result_type": "cancelled",
                    "sql": query
                } for query in queries]
        
        # Automatically enforce ROWNUM limit for all queries
        enforced_queries = []
        for query in queries:
            enforced_query = self._enforce_rownum_limit(query)
            enforced_queries.append(enforced_query)

        def execute_single_query(query):
            """Execute a single query and return result with query included"""
            timeout_seconds = self.sql_timeout_seconds
            execution_result = {"completed": False, "error": None, "cursor": None}

            def execute_with_timeout():
                try:
                    cursor = self.oracle_connection.cursor()
                    cursor.execute(query)
                    execution_result["cursor"] = cursor
                    execution_result["completed"] = True
                except Exception as e:
                    execution_result["error"] = str(e)

            exec_thread = threading.Thread(target=execute_with_timeout, daemon=True)
            exec_thread.start()
            exec_thread.join(timeout=timeout_seconds)

            # Check if timed out
            if not execution_result["completed"] and execution_result["error"] is None:
                return {
                    "success": False,
                    "error": f"TIMEOUT: Query exceeded {timeout_seconds} second limit",
                    "result_type": "timeout",
                    "timeout_seconds": timeout_seconds,
                    "sql": query
                }

            # Check if error occurred
            if execution_result["error"]:
                return {
                    "success": False,
                    "error": execution_result["error"],
                    "result_type": "error",
                    "sql": query
                }

            try:
                cursor = execution_result["cursor"]

                # Determine result type
                sql_upper = query.upper().strip()
                
                if sql_upper.startswith('SELECT'):
                    columns = [desc[0] for desc in cursor.description]
                    rows = cursor.fetchall()
                    cursor.close()
                    
                    serializable_rows = []
                    for row in rows:
                        serializable_row = [convert_to_json_serializable(cell) for cell in row]
                        serializable_rows.append(serializable_row)
                    
                    return {
                        "success": True,
                        "result_type": "select",
                        "columns": columns,
                        "rows": serializable_rows,
                        "row_count": len(serializable_rows),
                        "sql": query
                    }
                    
                elif sql_upper.startswith(('INSERT', 'UPDATE', 'DELETE')):
                    row_count = cursor.rowcount
                    self.oracle_connection.commit()
                    cursor.close()
                    
                    return {
                        "success": True,
                        "result_type": "dml",
                        "row_count": row_count,
                        "message": f"{row_count} row(s) affected",
                        "sql": query
                    }
                    
                else:
                    self.oracle_connection.commit()
                    cursor.close()
                    
                    return {
                        "success": True,
                        "result_type": "ddl",
                        "message": "Statement executed successfully",
                        "sql": query
                    }
                    
            except Exception as e:
                return {
                    "success": False,
                    "error": str(e),
                    "result_type": "error",
                    "sql": query
                }
        
        # Execute queries in parallel using ThreadPoolExecutor with progress tracking
        results = []
        max_workers = min(8, len(enforced_queries))  # Increased from 4 to 8 for larger query sets

        # Track completion progress
        completed_count = [0]  # Use list for mutable reference in thread
        total_count = len(enforced_queries)
        start_time = time.time()
        progress_active = [True]
        max_timeout = self.sql_timeout_seconds

        # Progress spinner thread to show real-time status
        def show_progress():
            spinner_chars = ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏']
            idx = 0
            while progress_active[0]:
                elapsed = int(time.time() - start_time)
                char = spinner_chars[idx % len(spinner_chars)]
                running = total_count - completed_count[0]
                msg = f"\r{char} Executing: {completed_count[0]}/{total_count} completed, {running} running ({elapsed}s / max {max_timeout}s per query) [Ctrl+C to cancel]"
                print(msg, end='', flush=True)
                time.sleep(0.1)
                idx += 1

        progress_thread = threading.Thread(target=show_progress, daemon=True)
        progress_thread.start()

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
                # Submit all queries (with ROWNUM enforcement applied)
                future_to_query = {executor.submit(execute_single_query, query): query for query in enforced_queries}

                # Collect results as they complete with progress indicator
                for future in concurrent.futures.as_completed(future_to_query):
                    # Check if conversation was cancelled by signal handler
                    if self.conversation_cancelled:
                        raise ConversationCancelled()

                    try:
                        result = future.result(timeout=300)  # 5 minute timeout per query
                        results.append(result)
                        completed_count[0] += 1

                        # Check if conversation was cancelled after result
                        if self.conversation_cancelled:
                            raise ConversationCancelled()

                    except concurrent.futures.TimeoutError:
                        query = future_to_query[future]
                        results.append({
                            "success": False,
                            "error": "Query timeout (5 minutes)",
                            "result_type": "error",
                            "sql": query
                        })
                        completed_count[0] += 1

                    except Exception as e:
                        query = future_to_query[future]

                        # Check if this is an Oracle cancellation error (ORA-01013)
                        error_str = str(e)
                        if "ORA-01013" in error_str or self.conversation_cancelled:
                            # User cancelled execution
                            raise ConversationCancelled()

                        results.append({
                            "success": False,
                            "error": f"Execution error: {error_str}",
                            "result_type": "error",
                            "sql": query
                        })
                        completed_count[0] += 1

        except (KeyboardInterrupt, ConversationCancelled):
            # User cancelled with Ctrl+C during execution
            raise ConversationCancelled()

        finally:
            # Stop progress spinner
            progress_active[0] = False
            time.sleep(0.15)  # Wait for spinner thread to finish
            print("\r" + " " * 120 + "\r", end='', flush=True)  # Clear spinner line

        # Show completion summary
        total_elapsed = int(time.time() - start_time)
        print(f"✅ Parallel execution completed: {total_count} queries finished in {total_elapsed}s")

        # Separate successful and failed results
        successful_results = [r for r in results if r["success"]]
        failed_results = [r for r in results if not r["success"]]

        # Separate timeout errors from syntax errors
        timeout_results = [r for r in failed_results if r.get("result_type") == "timeout"]
        syntax_error_results = [r for r in failed_results if r.get("result_type") != "timeout"]

        # Display initial results and capture optimized results from timeouts
        optimized_successful_results = []
        for result in results:
            displayed_result = self._display_sql_results(result["sql"], result)

            # If a timeout was optimized and succeeded, capture the successful result
            if result.get("result_type") == "timeout" and displayed_result and displayed_result.get("success"):
                optimized_successful_results.append(displayed_result)

        # Add optimized successful results to the successful list
        successful_results.extend(optimized_successful_results)

        # Update counts to reflect optimizations
        remaining_timeouts = len(timeout_results) - len(optimized_successful_results)
        print(f"✅ Initial execution: {len(successful_results)} succeeded, {len(failed_results)} failed ({remaining_timeouts} remaining timeouts, {len(syntax_error_results)} syntax errors)")

        # Timeout errors are already handled by _display_sql_results with optimization flow
        # Only attempt SQL error correction for syntax errors if this is a top-level call
        # CRITICAL: Prevent infinite recursion - if skip_confirmation=True, we're already inside
        # a correction retry, so don't start a NEW correction process
        if syntax_error_results and not skip_confirmation:
            corrected_results = self._correct_sql_errors(syntax_error_results)
            successful_results.extend(corrected_results)
        elif syntax_error_results and skip_confirmation:
            # We're in a retry - don't recurse, just report the failures
            print(f"⚠️  {len(syntax_error_results)} queries still failed after correction - will be tracked by parent retry logic")

        final_success_count = len(successful_results)
        final_total_count = len(enforced_queries)
        print(f"🎯 Final results: {final_success_count}/{final_total_count} queries successful")

        # When skip_confirmation=True (we're in a correction retry), return ALL results
        # (both successful and failed) so parent can track retry counts properly
        # When skip_confirmation=False (top-level call), return only successful results
        if skip_confirmation:
            # Return all results in original order for proper retry tracking
            return results
        else:
            return successful_results  # Return only successful results for top-level calls
    
    def _correct_sql_errors(self, failed_results: List[Dict], max_retries: int = 3) -> List[Dict]:
        """Correct SQL errors with per-query retry tracking"""
        corrected_results = []
        
        # Initialize retry tracking for each query
        query_tracker = {}
        for i, result in enumerate(failed_results):
            query_tracker[i] = {
                "query_data": result,
                "retry_count": 0,
                "status": "pending"  # pending, corrected, discarded
            }
        
        print(f"\n🔧 Starting SQL Error Correction for {len(failed_results)} failed queries")
        print(f"📊 Per-query retry limit: {max_retries} attempts")
        
        overall_attempt = 0
        max_overall_attempts = max_retries * len(failed_results) + 5  # Safety valve

        while True:
            overall_attempt += 1

            # Check if conversation was cancelled
            if self.conversation_cancelled:
                raise ConversationCancelled()

            # Safety valve - prevent infinite loops from unexpected bugs
            if overall_attempt > max_overall_attempts:
                print(f"⚠️  Safety valve triggered: exceeded {max_overall_attempts} overall attempts")
                print(f"❌ Stopping correction process to prevent infinite loop")
                # Mark all remaining pending queries as discarded
                for idx, tracker_data in query_tracker.items():
                    if tracker_data["status"] == "pending":
                        tracker_data["status"] = "discarded"
                        print(f"❌ Query {idx + 1}: Discarded due to safety valve")
                break

            # Get queries that still need correction
            pending_queries = {k: v for k, v in query_tracker.items()
                             if v["status"] == "pending" and v["retry_count"] < max_retries}

            if not pending_queries:
                break
            
            print(f"\n🔄 Overall Attempt #{overall_attempt}")

            # Prepare failed SQL data for backend
            failed_sqls = []
            query_indices = []
            for idx, tracker_data in pending_queries.items():
                failed_sqls.append({
                    "sql": tracker_data["query_data"]["sql"],
                    "error": tracker_data["query_data"]["error"]
                })
                query_indices.append(idx)

            try:
                # Call dedicated SQL error correction endpoint
                payload = {
                    "failed_sqls": failed_sqls,
                    "client_version": self.client_version
                }

                # Include Oracle version information
                if self.oracle_version:
                    payload["oracle_version"] = self.oracle_version

                # Show spinner while correcting SQL errors
                spinner = Spinner(f"Processing {len(pending_queries)} queries needing correction (can take up to 2 minutes)")
                self.current_spinner = spinner
                response = None
                request_error = None

                def make_request():
                    nonlocal response, request_error
                    try:
                        response = requests.post(
                            f"{self.backend_url}/sql-error-correction",
                            json=payload,
                            timeout=120  # 2 minute timeout for error correction
                        )
                    except Exception as e:
                        request_error = e

                try:
                    with spinner:
                        # Start request in background thread
                        request_thread = threading.Thread(target=make_request)
                        request_thread.daemon = True
                        request_thread.start()

                        # Poll until completion or cancellation
                        while request_thread.is_alive():
                            if self.conversation_cancelled:
                                # Wait for thread to finish cleanly (max 0.5 seconds)
                                request_thread.join(timeout=0.5)
                                raise ConversationCancelled()
                            time.sleep(0.1)  # Check every 100ms

                finally:
                    self.current_spinner = None

                # Handle request errors
                if request_error:
                    if isinstance(request_error, requests.exceptions.ConnectionError):
                        print("❌ Cannot connect to SQL correction service")
                        # Mark all pending queries with max retries to end the process
                        for idx in query_indices:
                            query_tracker[idx]["retry_count"] = max_retries
                            query_tracker[idx]["status"] = "discarded"
                        break
                    elif isinstance(request_error, requests.exceptions.Timeout):
                        print(f"❌ SQL correction timeout (>{120}s)")
                        # Mark all pending queries with max retries to end the process
                        for idx in query_indices:
                            query_tracker[idx]["retry_count"] = max_retries
                            query_tracker[idx]["status"] = "discarded"
                        break
                    else:
                        print(f"❌ SQL correction error: {request_error}")
                        # Mark all pending queries with max retries to end the process
                        for idx in query_indices:
                            query_tracker[idx]["retry_count"] = max_retries
                            query_tracker[idx]["status"] = "discarded"
                        break

                # Check if conversation was cancelled after thread completion
                if self.conversation_cancelled:
                    raise ConversationCancelled()
                
                if response.status_code == 200:
                    result = response.json()
                    corrected_sqls = result.get("corrected_sqls", [])

                    if len(corrected_sqls) != len(failed_sqls):
                        print(f"⚠️  Warning: Expected {len(failed_sqls)} corrections, got {len(corrected_sqls)}")
                        print(f"❌ Backend correction service returned incorrect number of results")
                        # Mark all pending queries as having used a retry attempt to prevent infinite loop
                        for idx in query_indices:
                            query_tracker[idx]["retry_count"] += 1
                            if query_tracker[idx]["retry_count"] >= max_retries:
                                query_tracker[idx]["status"] = "discarded"
                                print(f"❌ Query {idx + 1}: Discarded due to correction service error")
                        continue
                    
                    print(f"✅ Received {len(corrected_sqls)} corrected SQL statements")

                    # Execute corrected SQLs (confirmation handled by _execute_parallel_queries based on silent_mode)
                    # CRITICAL: Use skip_confirmation=True to prevent recursive correction loops
                    # We're already inside _correct_sql_errors, so failed queries should be handled by the retry loop,
                    # not trigger a NEW nested correction process
                    print("\n🔄 Ready to execute corrected SQL statements")

                    re_execution_results = self._execute_parallel_queries(corrected_sqls, skip_confirmation=True)

                    # Check if user cancelled during execution
                    if re_execution_results and re_execution_results[0].get("result_type") == "cancelled":
                        print("❌ Corrected query execution cancelled by user")
                        # Mark all pending queries as discarded
                        for idx in query_indices:
                            if query_tracker[idx]["status"] == "pending":
                                query_tracker[idx]["status"] = "discarded"
                        break

                    # Process results for each query individually
                    for i, result in enumerate(re_execution_results):
                        query_idx = query_indices[i]
                        query_tracker[query_idx]["retry_count"] += 1
                        
                        if result["success"]:
                            # Query succeeded - mark as corrected
                            query_tracker[query_idx]["status"] = "corrected"
                            corrected_results.append(result)
                            print(f"✅ Query {query_idx + 1}: Corrected successfully (attempt #{query_tracker[query_idx]['retry_count']})")
                        else:
                            # Query still failed
                            if query_tracker[query_idx]["retry_count"] >= max_retries:
                                # Max retries reached - discard this query
                                query_tracker[query_idx]["status"] = "discarded"
                                print(f"❌ Query {query_idx + 1}: Discarded after {max_retries} attempts")
                                print(f"   SQL: {result['sql'][:50]}...")
                                print(f"   Final error: {result['error']}")
                            else:
                                # Still has retries left
                                remaining = max_retries - query_tracker[query_idx]["retry_count"]
                                print(f"🔄 Query {query_idx + 1}: Failed attempt #{query_tracker[query_idx]['retry_count']}, {remaining} retries left")
                    
                else:
                    print(f"❌ SQL correction service error (HTTP {response.status_code})")
                    # Mark all pending queries with max retries to end the process
                    for idx in query_indices:
                        query_tracker[idx]["retry_count"] = max_retries
                        query_tracker[idx]["status"] = "discarded"
                    break

            except ConversationCancelled:
                # Re-raise cancellation exception
                raise
            except Exception as e:
                # Catch any other unexpected errors not already handled by spinner
                print(f"❌ Unexpected error during SQL correction: {e}")
                for idx in query_indices:
                    query_tracker[idx]["retry_count"] = max_retries
                    query_tracker[idx]["status"] = "discarded"
                break
        
        # Final summary
        corrected_count = len([t for t in query_tracker.values() if t["status"] == "corrected"])
        discarded_count = len([t for t in query_tracker.values() if t["status"] == "discarded"])
        
        print(f"\n📊 SQL Error Correction Summary:")
        print(f"✅ Successfully corrected: {corrected_count}/{len(failed_results)} queries")
        print(f"❌ Discarded after max retries: {discarded_count}/{len(failed_results)} queries")
        
        if discarded_count > 0:
            print(f"\n⚠️  Discarded queries (uncorrectable):")
            for idx, tracker_data in query_tracker.items():
                if tracker_data["status"] == "discarded":
                    sql = tracker_data["query_data"]["sql"]
                    error = tracker_data["query_data"]["error"]
                    print(f"   - {sql[:50]}... → {error}")
        
        return corrected_results
    
    def _discover_database_environment(self):
        """Discover database environment using LLM-generated queries"""
        print("\n🔍 Discovering database environment...")
        
        try:
            # Request environment discovery queries from backend
            payload = {
                "type": "environment_discovery",
                "content": "environment_discovery",
                "client_version": self.client_version
            }
            
            print("🔄 Requesting environment discovery queries...")
            
            response = requests.post(
                f"{self.backend_url}/analyze",
                json=payload,
                timeout=LLM_TIMEOUT
            )
            
            if response.status_code == 200:
                result = response.json()
                llm_response = result.get("response", "No response")
                
                try:
                    # Parse the LLM response to get environment queries
                    response_data = self._parse_json_response(llm_response)
                    
                    if response_data.get("type") == "sql_execute":
                        environment_queries = response_data.get("content", [])
                        if isinstance(environment_queries, list) and environment_queries:
                            print(f"✅ Received {len(environment_queries)} environment discovery queries")

                            # Extract explanation if available
                            metadata = response_data.get("metadata", {})
                            explanation = metadata.get("explanation")

                            # Execute environment queries using existing parallel execution
                            print("🔄 Executing environment discovery queries...")
                            env_results = self._execute_parallel_queries(environment_queries, explanation=explanation)
                            
                            # Check if user cancelled execution
                            if env_results and env_results[0].get("result_type") == "cancelled":
                                print("🛑 Database environment discovery cancelled by user.")
                                return False
                            
                            # Summarize environment results
                            if env_results:
                                print("🔄 Summarizing database environment...")
                                env_summary = self._summarize_sql_results(env_results)
                                
                                # Add environment summary to memory
                                if isinstance(env_summary, list) and env_summary and isinstance(env_summary[0], dict):
                                    # Array of observation objects from summarization
                                    for obs in env_summary:
                                        self._add_to_memory("observations", obs)
                                else:
                                    # Convert to clean JSON format
                                    env_observation = {
                                        "content": f"DATABASE ENVIRONMENT: {env_summary}",
                                        "type": "observation"
                                    }
                                    self._add_to_memory("observations", env_observation)
                                
                                print("✅ Database environment discovered and added to investigation memory")
                                return True
                            else:
                                print("⚠️  No environment data could be gathered")
                                return False
                        else:
                            print("⚠️  No environment queries received from LLM")
                            return False
                    else:
                        print("⚠️  LLM did not return SQL queries for environment discovery")
                        return False
                        
                except Exception as e:
                    print(f"❌ Failed to parse environment discovery response: {e}")
                    return False
            else:
                print(f"❌ Environment discovery request failed (HTTP {response.status_code})")
                return False
                
        except requests.exceptions.ConnectionError:
            print(f"❌ Cannot connect to backend for environment discovery")
            return False
        except requests.exceptions.Timeout:
            print(f"❌ Environment discovery request timeout")
            return False
        except Exception as e:
            print(f"❌ Environment discovery failed: {e}")
            return False
    
    def _summarize_sql_results(self, sql_results: List[Dict]) -> str:
        """Send SQL results to backend summarizer service"""
        if not self.memory["initial_user_request"] or not self.memory["current_hypotheses"]:
            # Set default values if tracking data missing
            initial_request = self.memory["initial_user_request"] or "Database investigation requested"
            hypotheses = self.memory["current_hypotheses"] or "Investigating potential database issues"
        else:
            initial_request = self.memory["initial_user_request"]
            hypotheses = self.memory["current_hypotheses"]
        
        try:
            payload = {
                "sql_results": sql_results,
                "initial_user_request": initial_request,
                "current_hypotheses": hypotheses,
                "client_version": self.client_version,
                "oracle_version": self.oracle_version
            }

            # Show spinner while summarizing SQL results
            spinner = Spinner("AI is summarizing SQL results")
            self.current_spinner = spinner
            response = None
            request_error = None

            def make_request():
                nonlocal response, request_error
                try:
                    response = requests.post(
                        f"{self.backend_url}/summarize",
                        json=payload,
                        timeout=60  # Shorter timeout for summarization
                    )
                except Exception as e:
                    request_error = e

            try:
                with spinner:
                    # Start request in background thread
                    request_thread = threading.Thread(target=make_request)
                    request_thread.daemon = True
                    request_thread.start()

                    # Poll until completion or cancellation
                    while request_thread.is_alive():
                        if self.conversation_cancelled:
                            # Wait for thread to finish cleanly (max 0.5 seconds)
                            request_thread.join(timeout=0.5)
                            raise ConversationCancelled()
                        time.sleep(0.1)  # Check every 100ms

            finally:
                self.current_spinner = None

            # Handle request errors
            if request_error:
                if isinstance(request_error, requests.exceptions.ConnectionError):
                    error_msg = "Cannot connect to summarization service"
                    print(f"❌ {error_msg}")
                    raise Exception(error_msg) from request_error
                elif isinstance(request_error, requests.exceptions.Timeout):
                    error_msg = "Summarization service timeout"
                    print(f"❌ {error_msg}")
                    raise Exception(error_msg) from request_error
                else:
                    error_msg = f"Summarization error: {request_error}"
                    print(f"❌ {error_msg}")
                    raise Exception(error_msg) from request_error

            # Check if conversation was cancelled after thread completion
            if self.conversation_cancelled:
                raise ConversationCancelled()
            
            if response.status_code == 200:
                result = response.json()
                # Handle new "content" format with observation objects
                if "content" in result:
                    content_array = result["content"]
                    # Extract content from observation objects and return the full array
                    return content_array
                else:
                    # Fallback for old "observations" format
                    observations = result.get("observations", "No observations generated")
                    print("✅ Summarization completed")
                    
                    # Display the summary before sending to analytical LLM
                    print("\n📋 SUMMARY:")
                    print("-" * 60)
                    print(observations)
                    print("-" * 60)
                    
                    return observations
            else:
                error_msg = f"Summarization service error (HTTP {response.status_code})"
                print(f"❌ {error_msg}")
                raise Exception(error_msg)

        except ConversationCancelled:
            # Re-raise cancellation exception
            raise
        except Exception as e:
            # Let other exceptions propagate with their original error messages
            raise
    
    def _display_llm_response(self, llm_response):
        try:
            llm_response = llm_response.strip()
            response_data = self._parse_json_response(llm_response)
            
            content = response_data.get("content", "")
            next_step = response_data.get("next_step", "unknown")
            metadata = response_data.get("metadata", {})
            explanation = metadata.get("explanation", "No explanation provided")
            
            # Track initial user request and hypotheses for summarization
            if not self.memory["initial_user_request"] and metadata.get("initial_user_request"):
                self.memory["initial_user_request"] = metadata["initial_user_request"]
            if metadata.get("explanation"):
                self.memory["current_hypotheses"] = explanation  # Use explanation as current hypotheses
            
            # Update investigation memory
            if explanation:
                self.memory["current_focus"] = explanation
            
            # Check if investigation needs conclusion
            if next_step == "conclusion":
                self.memory["investigation_complete"] = True
            
            # Display formatted response
            print("\n" + "="*60)
            
            if next_step == "conclusion":
                print("🎯 READY FOR CONCLUSION")
                print("-" * 60)
                print(f"💡 {explanation}")
                print()

                # Call conclusion API
                try:
                    conclusion, next_steps = self._get_final_conclusion()

                    print("\n" + "="*60)
                    print("📝 FINAL CONCLUSION")
                    print("-" * 60)
                    self.console.print(Markdown(conclusion))
                    print("="*60)

                    # Display next steps if available
                    if next_steps:
                        print("\n🔮 SUGGESTED NEXT STEPS:")
                        for i, step in enumerate(next_steps, 1):
                            if i == 1:
                                print(f"  {i}. {step} (Recommended)")
                            else:
                                print(f"  {i}. {step}")
                        print("\n💡 Type 1-{} to investigate, or describe your own investigation".format(len(next_steps)))

                    # Flush memory after successful conclusion for fresh start
                    print("\n🔄 Investigation complete - clearing memory for next investigation...")
                    self._flush_observation_memory()

                except Exception as e:
                    print(f"❌ Failed to get conclusion: {e}")
                
            elif next_step == "sql_execute":
                if self.connected and self.oracle_connection:
                    # Check if content is a list of queries for parallel execution
                    if isinstance(content, list) and len(content) >= 1:
                        # Execute queries in parallel (confirmation will happen inside)
                        print("🔄 Parallel SQL Execution")
                        print("-" * 60)
                        parallel_results = self._execute_parallel_queries(content, explanation=explanation)

                        # Check if execution was cancelled
                        if parallel_results and parallel_results[0].get("result_type") == "cancelled":
                            print("\n🛑 SQL execution cancelled by user.")
                            print("="*60)
                            return
                        
                        # Generate observations using summarizer
                        successful_results = [r for r in parallel_results if r["success"]]
                        if successful_results:
                            try:
                                observations = self._summarize_sql_results(successful_results)
                                
                                # Store observations - expect array from summarizer
                                for obs in observations:
                                    self._add_to_memory("observations", obs)
                                
                                # Send observations to LLM for next steps analysis
                                print(f"\n🔄 Sending observations to CopsIT AI ({self.backend_url}) for next steps...")
                                self._send_sql_results_for_analysis()
                            except Exception as e:
                                print(f"❌ Summarization failed: {e}")
                                print("💔 Investigation cannot continue without summarization")
                                return  # Stop the investigation
                    else:
                        # Single query execution (confirmation will happen inside)
                        sql_results = self._execute_sql(content if isinstance(content, str) else content[0], explanation=explanation)

                        # Check if execution was cancelled
                        if sql_results.get("result_type") == "cancelled":
                            print("\n🛑 SQL execution cancelled by user.")
                            print("="*60)
                            return

                        self._display_sql_results(content if isinstance(content, str) else content[0], sql_results)
                        
                        # Auto-send SQL results back to LLM for analysis
                        if sql_results["success"]:
                            print(f"\n🔄 Sending results to CopsIT AI ({self.backend_url}) for analysis...")
                            self._send_sql_results_for_analysis()
                else:
                    print("🗃️  SQL EXECUTION REQUIRED")
                    print("-" * 60)
                    if isinstance(content, list):
                        print(f"Parallel SQL Statements ({len(content)}):")
                        for i, query in enumerate(content, 1):
                            print(f"```sql\n-- Query {i}\n{query}\n```")
                    else:
                        print("SQL Statement:")
                        print(f"```sql\n{content}\n```")
                    print(f"\n💡 {explanation}")
                    print("\n⚠️  Not connected to Oracle database. Use 'connect' command first.")
                
            else:
                print("❓ UNKNOWN NEXT STEP")
                print("-" * 60)
                print(f"Next Step: {next_step}")
                print(f"Content: {content}")
                print(f"Explanation: {explanation}")
            
            print("="*60)
            
        except ConversationCancelled:
            # Re-raise cancellation exceptions - don't catch them here
            raise
        except ValueError as e:
            # JSON parsing failed - fall back to raw response display
            print("⚠️  Response format issue detected - displaying raw response...")
            print("\n" + "="*60)
            print("🤖 AI RESPONSE (raw format)")
            print("-" * 60)
            print(llm_response)
            print("="*60)
        except Exception as e:
            print(f"\n❌ Error parsing LLM response: {e}")
            print(f"💌 Please report this issue to: {COPSIT_SUPPORT_EMAIL}")
            print("Raw response:")
            print(llm_response)
    
    def _add_conclusion_summary(self, summary):
        """Add summary to persistent conclusion summaries (rolling window of 10)"""
        if summary:
            # Handle both string (legacy) and dict (new structured) format
            if isinstance(summary, dict):
                # New structured format (may include optional next_steps)
                if "user_input" in summary and "conclusion" in summary:
                    self.conclusion_summaries.append(summary)  # Append = chronological order (oldest→newest)
                    user_input = summary["user_input"][:30] + "..." if len(summary["user_input"]) > 30 else summary["user_input"]
                    next_steps_info = f" with {len(summary['next_steps'])} next steps" if "next_steps" in summary else ""
                    print(f"📝 Stored conclusion summary ({len(self.conclusion_summaries)}/10): {user_input}{next_steps_info}")
                else:
                    print("⚠️ Invalid summary structure - skipping")
                    return
            elif isinstance(summary, str) and summary.strip():
                # Legacy string format - convert to new structure
                legacy_summary = {
                    "user_input": "Legacy request",
                    "conclusion": summary.strip()
                }
                self.conclusion_summaries.append(legacy_summary)  # Append = chronological order (oldest→newest)
                print(f"📝 Stored legacy conclusion summary ({len(self.conclusion_summaries)}/10): {summary[:50]}...")
            else:
                return

            # Keep only the last 10 summaries (most recent 10, discarding oldest)
            if len(self.conclusion_summaries) > 10:
                self.conclusion_summaries = self.conclusion_summaries[-10:]  # Keep last 10 items
    
    def _display_memory_dump(self):
        """Display prettified memory content for debugging and user awareness"""
        print("\n" + "="*70)
        print("🧠 MEMORY DUMP")
        print("="*70)
        
        # Investigation Memory
        print("\n📋 INVESTIGATION MEMORY:")
        print("-" * 40)
        
        if self.memory["original_request"]:
            print(f"🎯 Original Request: {self.memory['original_request']}")
        else:
            print("🎯 Original Request: None")
            
        if self.memory["current_focus"]:
            print(f"🔍 Current Focus: {self.memory['current_focus']}")
        else:
            print("🔍 Current Focus: None")
            
        if self.memory["observations"]:
            print(f"\n📊 Observations ({len(self.memory['observations'])}):")
            for i, obs in enumerate(self.memory["observations"], 1):
                content = obs.get("content", "No content")
                # Truncate long observations for readability
                if len(content) > 150:
                    content = content[:147] + "..."
                print(f"  {i}. {content}")
        else:
            print("\n📊 Observations: None")
            
        if self.memory["investigation_complete"]:
            print("✅ Status: Investigation marked as complete")
        else:
            print("🔄 Status: Investigation ongoing")
        
        # Conclusion Summaries (Persistent Memory)
        print("\n📝 CONCLUSION SUMMARIES (Persistent):")
        print("-" * 40)
        
        if self.conclusion_summaries:
            print(f"Stored: {len(self.conclusion_summaries)}/10 (rolling window)")
            for i, summary in enumerate(self.conclusion_summaries, 1):
                if isinstance(summary, dict):
                    # New structured format
                    user_input = summary.get("user_input", "Unknown")
                    conclusion = summary.get("conclusion", "No conclusion")
                    # Truncate for readability
                    if len(user_input) > 40:
                        user_input = user_input[:37] + "..."
                    if len(conclusion) > 120:
                        conclusion = conclusion[:117] + "..."
                    print(f"  {i}. {user_input} → {conclusion}")
                else:
                    # Legacy string format
                    display_summary = str(summary)
                    if len(display_summary) > 160:
                        display_summary = display_summary[:157] + "..."
                    print(f"  {i}. [Legacy] {display_summary}")
        else:
            print("No conclusion summaries stored")
        
        # Connection Status
        print("\n🔗 CONNECTION STATUS:")
        print("-" * 40)
        
        if self.connected and self.oracle_connection:
            print(f"✅ Connected to Oracle")
            if self.oracle_version:
                print(f"🔍 Oracle Version: {self.oracle_version}")
        else:
            print("❌ Not connected to Oracle")
        
        # Client Info
        print(f"\n🖥️  CLIENT INFO:")
        print("-" * 40)
        print(f"Client Version: {self.client_version}")
        print(f"Backend URL: {self.backend_url}")
        
        if self.backend_version:
            print(f"Backend Version: {self.backend_version}")
            if self.version_compatible is not None:
                status = "✅ Compatible" if self.version_compatible else "⚠️  Version mismatch"
                print(f"Compatibility: {status}")
        
        print("="*70)
    
    def _get_final_conclusion(self):
        """Get final conclusion from the conclusion API"""
        try:
            payload = {
                "type": "user",
                "content": "Please provide final conclusion",
                "client_version": self.client_version
            }

            # Include investigation memory in payload
            memory_context = self._get_memory_context()
            if memory_context["original_request"] or memory_context["observations"]:
                payload["investigation_memory"] = memory_context

            # Include Oracle version information
            if self.oracle_version:
                payload["oracle_version"] = self.oracle_version

            # Show spinner while waiting for conclusion
            spinner = Spinner("Generating final conclusion (can take up to 2 minutes)")
            self.current_spinner = spinner
            response = None
            request_error = None

            def make_request():
                nonlocal response, request_error
                try:
                    response = requests.post(
                        f"{self.backend_url}/conclude",
                        json=payload,
                        timeout=120  # 2 minute timeout for conclusion
                    )
                except Exception as e:
                    request_error = e

            try:
                with spinner:
                    # Start request in background thread
                    request_thread = threading.Thread(target=make_request)
                    request_thread.daemon = True
                    request_thread.start()

                    # Poll until completion or cancellation
                    while request_thread.is_alive():
                        if self.conversation_cancelled:
                            # Wait for thread to finish cleanly (max 0.5 seconds)
                            request_thread.join(timeout=0.5)
                            return "Conclusion request cancelled by user", []
                        time.sleep(0.1)  # Check every 100ms

            finally:
                self.current_spinner = None

            # Handle request errors
            if request_error:
                if isinstance(request_error, requests.exceptions.ConnectionError):
                    error_msg = "Cannot connect to conclusion service"
                    print(f"❌ {error_msg}")
                    return f"Connection error: {error_msg}", []
                elif isinstance(request_error, requests.exceptions.Timeout):
                    error_msg = "Conclusion service timeout"
                    print(f"❌ {error_msg}")
                    return f"Timeout error: {error_msg}", []
                else:
                    error_msg = f"Conclusion error: {request_error}"
                    print(f"❌ {error_msg}")
                    return f"Unexpected error: {error_msg}", []

            # Check if conversation was cancelled after thread completion
            if self.conversation_cancelled:
                return "Conclusion request cancelled by user", []

            if response.status_code == 200:
                result = response.json()
                conclusion = result.get("response", "No conclusion provided")
                summary = result.get("summary", "Investigation completed")
                next_steps = result.get("next_steps", [])

                # Add next_steps to summary for historical context (only for storage)
                if isinstance(summary, dict) and next_steps:
                    summary["next_steps"] = next_steps

                # Store summary in persistent memory
                self._add_conclusion_summary(summary)

                # Store next steps temporarily for user selection
                self.last_next_steps = next_steps

                return conclusion, next_steps
            else:
                error_msg = f"Conclusion service error (HTTP {response.status_code})"
                print(f"❌ {error_msg}")
                return f"Failed to generate conclusion: {error_msg}", []

        except Exception as e:
            error_msg = f"Conclusion error: {e}"
            print(f"❌ {error_msg}")
            return f"Unexpected error: {error_msg}", []
    
    def check_version_compatibility(self):
        """Check version compatibility with backend"""
        if self.backend_version is None:
            try:
                response = requests.get(f"{self.backend_url}/health", timeout=10)
                if response.status_code == 200:
                    health_data = response.json()
                    self.backend_version = health_data.get("version", "unknown")
                    
                    # Simple version compatibility check (major.minor)
                    client_major_minor = ".".join(self.client_version.split(".")[:2])
                    backend_major_minor = ".".join(self.backend_version.split(".")[:2])
                    
                    self.version_compatible = (client_major_minor == backend_major_minor)
                    
                    if not self.version_compatible:
                        print(f"⚠️  Version mismatch detected!")
                        print(f"   Client version: {self.client_version}")
                        print(f"   Backend version: {self.backend_version}")
                        print(f"   Please download the latest client from: {COPSIT_WEBSITE}")
                        print(f"💌 Need help? Contact: {COPSIT_SUPPORT_EMAIL}")
                        return False
                else:
                    print(f"⚠️  Could not check backend version (HTTP {response.status_code})")
                    self.version_compatible = None
            except Exception as e:
                print(f"⚠️  Could not check version compatibility: {e}")
                self.version_compatible = None
        
        return self.version_compatible != False  # Allow None (unknown) but block False
    
    def send_query_to_backend(self, query):
        try:
            # Check version compatibility before first request
            if not self.check_version_compatibility():
                sys.exit(1)
            
            # Set conversation state
            self.in_conversation = True
            self.conversation_cancelled = False
            
            # Add user query to memory and legacy session history
            self._add_to_memory("user", query)
            self._add_to_session_history("user", query)
            
            # Capture initial user request if not set
            if not self.memory["initial_user_request"]:
                self.memory["initial_user_request"] = query
            
            payload = {
                "type": "user", 
                "content": query,
                "client_version": self.client_version
            }
            
            # Include investigation memory in payload
            memory_context = self._get_memory_context()
            if memory_context["original_request"] or memory_context["observations"]:
                payload["investigation_memory"] = memory_context
            
            # Include legacy session history as fallback
            if self.session_history:
                payload["session_history"] = self.session_history
            
            
            # Include Oracle version information
            if self.oracle_version:
                payload["oracle_version"] = self.oracle_version
            
            # Debug: Display investigation memory before API call (always show)
            print("\n" + "="*60)
            print("🧠 INVESTIGATION MEMORY")
            print("-" * 60)
            
            if memory_context:
                if memory_context.get("original_request"):
                    print(f"📋 Original Request: {memory_context['original_request']}")
                else:
                    print("📋 Original Request: None")
                
                if memory_context.get("current_focus"):
                    print(f"🎯 Current Focus: {memory_context['current_focus']}")
                else:
                    print("🎯 Current Focus: None")
                
                if memory_context.get("observations"):
                    print(f"📊 Observations ({len(memory_context['observations'])}):")
                    for i, obs in enumerate(memory_context["observations"], 1):
                        content = obs.get("content", "No content")[:200]
                        if len(obs.get("content", "")) > 200:
                            content += "..."
                        print(f"  {i}. {content}")
                else:
                    print("📊 Observations: None")
                
                if memory_context.get("investigation_complete"):
                    print("✅ Status: Investigation marked as complete")
                else:
                    print("🔄 Status: Investigation ongoing")
            else:
                print("📋 Original Request: None")
                print("🎯 Current Focus: None")
                print("📊 Observations: None")
                print("🔄 Status: No memory context available")
            
            print("="*60)
            
            # Show spinner while waiting for backend response
            timeout_min = LLM_TIMEOUT // 60
            spinner = Spinner(f"The AI is thinking on what to do next... (can take up to {timeout_min} minute{'s' if timeout_min > 1 else ''}, usually under 1 minute)")
            self.current_spinner = spinner
            response = None
            request_error = None
            
            def make_request():
                nonlocal response, request_error
                try:
                    response = requests.post(
                        f"{self.backend_url}/analyze",
                        json=payload,
                        timeout=LLM_TIMEOUT
                    )
                except Exception as e:
                    request_error = e
            
            try:
                with spinner:
                    # Start request in background thread
                    request_thread = threading.Thread(target=make_request)
                    request_thread.daemon = True
                    request_thread.start()
                    
                    # Poll until completion or cancellation
                    while request_thread.is_alive():
                        if self.conversation_cancelled:
                            print("Conversation cancelled.")
                            # Wait for thread to finish cleanly (max 0.5 seconds)
                            request_thread.join(timeout=0.5)
                            print()  # Blank line before prompt
                            self._flush_observation_memory()
                            return
                        time.sleep(0.1)  # Check every 100ms
                        
            finally:
                self.current_spinner = None
            
            # Handle request errors
            if request_error:
                if not self.conversation_cancelled:
                    if isinstance(request_error, requests.exceptions.ConnectionError):
                        print(f"❌ Cannot connect to Copsit backend at {self.backend_url}\n")
                        print("Check:")
                        print(f"  • Network/firewall allows connection to {self.backend_url}")
                        print("  • Copsit needs internet access to communicate with Anthropic Claude API")
                        print("  • Your Oracle database does NOT need internet - CLI connects to it remotely")
                        print(f"\n💌 Need assistance? {COPSIT_SUPPORT_EMAIL}")
                    elif isinstance(request_error, requests.exceptions.Timeout):
                        timeout_min = LLM_TIMEOUT // 60
                        print(f"The LLM took too long to respond (>{timeout_min}min). Please retry with a more specific/simpler request.")
                        print(f"💌 Need assistance? Email: {COPSIT_SUPPORT_EMAIL}")
                    else:
                        print(f"❌ Backend communication error: {request_error}")
                        print(f"💌 Need assistance? Email: {COPSIT_SUPPORT_EMAIL}")
                print()  # Blank line before prompt
                self._flush_observation_memory()
                return
            
            # Check if conversation was cancelled after thread completion
            if self.conversation_cancelled:
                print("Conversation cancelled.")
                print()  # Blank line before prompt
                self._flush_observation_memory()
                return
            
            if response.status_code == 200:
                result = response.json()
                llm_response = result.get("response", "No response")
                
                
                # Add LLM response to session history (raw JSON response)
                self._add_to_session_history("llm", llm_response)
                
                self._display_llm_response(llm_response)
            elif response.status_code == 429:
                # Handle rate limit error
                try:
                    error_data = response.json()
                    message = error_data.get("message", "Rate limit exceeded")
                    retry_after = error_data.get("retry_after", 3600)
                    print(f"\n⚠️  {message}")
                    print(f"You can try again in {retry_after//60} minutes.")
                except:
                    print(f"\n⚠️  Rate limit reached. you're asking too much, wait a moment or request a paid plan ({COPSIT_SUPPORT_EMAIL}).")
            elif response.status_code == 413:
                # Handle payload too large error
                print(f"\n⚠️  Your request is too large for the server to process.")
                print(f"Try reducing the complexity of your query or starting a fresh session.")
                print(f"💌 If this persists, contact support: {COPSIT_SUPPORT_EMAIL}")
            elif response.status_code == 426:
                # Handle version compatibility error
                try:
                    error_data = response.json()
                    required_version = error_data.get("required_version", "latest")
                    print(f"\n⚠️  Client version incompatible with backend.")
                    print(f"   Your version: {self.client_version}")
                    print(f"   Required version: {required_version}")
                    print(f"   Please download the latest client from: {COPSIT_WEBSITE}")
                    print(f"💌 Need help? Contact: {COPSIT_SUPPORT_EMAIL}")
                except:
                    print(f"\n⚠️  Client version incompatible. Please update to the latest version.")
                    print(f"   Download from: {COPSIT_WEBSITE}")
            else:
                print(f"Backend error: {response.status_code}")

        except ConversationCancelled:
            # User cancelled conversation - clean up and return to prompt
            print("\n🛑 Conversation cancelled by user")
            self._flush_observation_memory()
            sys.stdout.flush()  # Flush terminal output
            return

        finally:
            # Reset conversation state
            self.in_conversation = False
    
    def _send_sql_results_for_analysis(self):
        """Send SQL results back to LLM for automatic analysis"""
        try:
            # Get the latest SQL result from session history
            latest_sql_result = None
            if self.session_history:
                for entry in reversed(self.session_history):
                    if entry.get("type") == "sql_result":
                        latest_sql_result = entry.get("content")
                        break
            
            if not latest_sql_result:
                print("⚠️  No SQL results found to analyze")
                return
            
            # Send actual SQL results for analysis
            payload = {
                "type": "sql_result",
                "content": latest_sql_result,
                "client_version": self.client_version
            }
            
            # Include investigation memory for context
            memory_context = self._get_memory_context()
            if memory_context["original_request"] or memory_context["observations"]:
                payload["investigation_memory"] = memory_context
            
            # Include session history as fallback
            if self.session_history:
                payload["session_history"] = self.session_history
            
            # Include LLM context for automatic analysis (no user input, so context should be preserved)
            
            # Include Oracle version information
            if self.oracle_version:
                payload["oracle_version"] = self.oracle_version
            
            # Debug: Display investigation memory before API call (always show)
            print("\n" + "="*60)
            print("🧠 INVESTIGATION MEMORY (Auto-Analysis)")
            print("-" * 60)
            
            if memory_context:
                if memory_context.get("original_request"):
                    print(f"📋 Original Request: {memory_context['original_request']}")
                else:
                    print("📋 Original Request: None")
                
                if memory_context.get("current_focus"):
                    print(f"🎯 Current Focus: {memory_context['current_focus']}")
                else:
                    print("🎯 Current Focus: None")
                
                if memory_context.get("observations"):
                    print(f"📊 Observations ({len(memory_context['observations'])}):")
                    for i, obs in enumerate(memory_context["observations"], 1):
                        content = obs.get("content", "No content")[:200]
                        if len(obs.get("content", "")) > 200:
                            content += "..."
                        print(f"  {i}. {content}")
                else:
                    print("📊 Observations: None")
                
                if memory_context.get("investigation_complete"):
                    print("✅ Status: Investigation marked as complete")
                else:
                    print("🔄 Status: Investigation ongoing")
            else:
                print("📋 Original Request: None")
                print("🎯 Current Focus: None")
                print("📊 Observations: None")
                print("🔄 Status: No memory context available")
            
            print("="*60)
            
            # Show spinner while waiting for analysis response
            spinner = Spinner("AI is analyzing SQL results")
            self.current_spinner = spinner
            response = None
            request_error = None
            
            def make_request():
                nonlocal response, request_error
                try:
                    response = requests.post(
                        f"{self.backend_url}/analyze",
                        json=payload,
                        timeout=LLM_TIMEOUT
                    )
                except Exception as e:
                    request_error = e
            
            try:
                with spinner:
                    # Start request in background thread
                    request_thread = threading.Thread(target=make_request)
                    request_thread.daemon = True
                    request_thread.start()
                    
                    # Poll until completion or cancellation
                    while request_thread.is_alive():
                        if self.conversation_cancelled:
                            # Wait for thread to finish cleanly (max 0.5 seconds)
                            request_thread.join(timeout=0.5)
                            return
                        time.sleep(0.1)  # Check every 100ms
                        
            finally:
                self.current_spinner = None
            
            # Handle request errors
            if request_error:
                if not self.conversation_cancelled:
                    if isinstance(request_error, requests.exceptions.ConnectionError):
                        print(f"❌ Cannot connect to backend for analysis.")
                    elif isinstance(request_error, requests.exceptions.Timeout):
                        timeout_min = LLM_TIMEOUT // 60
                        print(f"The LLM took too long to respond (>{timeout_min}min). Please retry with a more specific/simpler request.")
                    else:
                        print(f"❌ Analysis request error: {request_error}")
                    print(f"💌 Need assistance? Email: {COPSIT_SUPPORT_EMAIL}")
                print()  # Blank line before prompt
                self._flush_observation_memory()
                return
            
            # Check if conversation was cancelled after thread completion
            if self.conversation_cancelled:
                return
            
            if response.status_code == 200:
                result = response.json()
                llm_response = result.get("response", "No response")
                
                
                # Add LLM analysis response to session history
                self._add_to_session_history("llm", llm_response)
                
                # Display the analysis (but don't trigger another feedback loop)
                self._display_llm_analysis_response(llm_response)
            elif response.status_code == 429:
                # Handle rate limit during analysis
                print(f"\n⚠️  Rate limit reached. you're asking too much, wait a moment or request a paid plan ({COPSIT_SUPPORT_EMAIL}).")
            elif response.status_code == 413:
                # Handle payload too large during analysis
                print(f"\n⚠️  Analysis request too large for server to process.")
                print(f"Try starting a fresh session to reduce context size.")
                print(f"💌 Contact support if needed: {COPSIT_SUPPORT_EMAIL}")
            else:
                print(f"Backend error during analysis: {response.status_code}")
                
        except requests.exceptions.ConnectionError:
            print(f"❌ Cannot connect to Copsit backend at {self.backend_url}\n")
            print("Check:")
            print(f"  • Network/firewall allows connection to {self.backend_url}")
            print("  • Copsit needs internet access to communicate with Anthropic Claude API")
            print("  • Your Oracle database does NOT need internet - CLI connects to it remotely")
            print(f"\n💌 Need assistance? {COPSIT_SUPPORT_EMAIL}")
            print()  # Blank line before prompt
            self._flush_observation_memory()
        except requests.exceptions.Timeout:
            timeout_min = LLM_TIMEOUT // 60
            print(f"The LLM took too long to respond (>{timeout_min}min). Please retry with a more specific/simpler request.")
            print(f"💌 Need assistance? Email: {COPSIT_SUPPORT_EMAIL}")
            print()  # Blank line before prompt
            self._flush_observation_memory()
        except Exception as e:
            print(f"❌ Analysis request failed: {e}")
            print(f"💌 Need assistance? Email: {COPSIT_SUPPORT_EMAIL}")
            print()  # Blank line before prompt
            self._flush_observation_memory()
    
    def _display_llm_analysis_response(self, llm_response):
        """Display LLM analysis without triggering feedback loop"""
        try:
            llm_response = llm_response.strip()
            response_data = self._parse_json_response(llm_response)
            
            content = response_data.get("content", "")
            next_step = response_data.get("next_step", "unknown")
            metadata = response_data.get("metadata", {})
            explanation = metadata.get("explanation", "No explanation provided")
            
            print("\n" + "="*60)
            print("🤖 AI ANALYSIS")
            print("-" * 60)
            
            if next_step == "conclusion":
                print("🎯 Investigation complete - generating final conclusion")
                print()

                # Call conclusion API
                try:
                    conclusion, next_steps = self._get_final_conclusion()
                    print("\n" + "="*60)
                    print("📝 FINAL CONCLUSION")
                    print("-" * 60)
                    self.console.print(Markdown(conclusion))
                    print("="*60)

                    # Display next steps if available
                    if next_steps:
                        print("\n🔮 SUGGESTED NEXT STEPS:")
                        for i, step in enumerate(next_steps, 1):
                            if i == 1:
                                print(f"  {i}. {step} (Recommended)")
                            else:
                                print(f"  {i}. {step}")
                        print("\n💡 Type 1-{} to investigate, or describe your own investigation".format(len(next_steps)))

                    # Flush memory after successful conclusion for fresh start
                    print("\n🔄 Investigation complete - clearing memory for next investigation...")
                    self._flush_observation_memory()

                except Exception as e:
                    print(f"❌ Failed to get conclusion: {e}")
                
            elif next_step == "sql_execute":
                # LLM wants to run more SQL - allow the feedback loop to continue
                if self.connected and self.oracle_connection:
                    print("🔍 LLM is requesting additional diagnostic SQL...")
                    
                    # Check if content is a list of queries for parallel execution
                    if isinstance(content, list) and len(content) >= 1:
                        print(f"🔄 Executing {len(content)} diagnostic queries in parallel...")
                        parallel_results = self._execute_parallel_queries(content, explanation=explanation)

                        # Check if user cancelled execution
                        if parallel_results and parallel_results[0].get("result_type") == "cancelled":
                            print("\n🛑 Diagnostic query execution cancelled by user.")
                            return
                        
                        # Generate observations from parallel results
                        successful_results = [r for r in parallel_results if r["success"]]
                        if successful_results:
                            try:
                                observations = self._summarize_sql_results(successful_results)
                                
                                # Store observations - expect array from summarizer
                                for obs in observations:
                                    self._add_to_memory("observations", obs)
                                
                                # Continue the investigation loop
                                print("\n🔄 Continuing investigation...")
                                self._send_sql_results_for_analysis()
                            except Exception as e:
                                print(f"❌ Summarization failed: {e}")
                                print("💔 Investigation cannot continue without summarization")
                                return  # Stop the analysis response
                    else:
                        # Single query execution
                        sql_results = self._execute_sql(content if isinstance(content, str) else content[0], explanation=explanation)

                        # Check if user cancelled execution
                        if sql_results.get("result_type") == "cancelled":
                            print("\n🛑 Diagnostic query execution cancelled by user.")
                            return

                        self._display_sql_results(content if isinstance(content, str) else content[0], sql_results)
                        
                        # Continue the investigation loop if SQL was successful
                        if sql_results["success"]:
                            print("\n🔄 Continuing investigation...")
                            self._send_sql_results_for_analysis()
                else:
                    if isinstance(content, list):
                        print(f"🗃️ LLM wants to execute {len(content)} parallel queries:")
                        for i, query in enumerate(content, 1):
                            print(f"Query {i}: {query}")
                    else:
                        print(f"🗃️ LLM wants to execute: {content}")
                    print(f"💡 {explanation}")
                    print("⚠️  Not connected to database")
                    
            elif response_type == "error":
                print(content.replace('\\n', '\n'))  # Handle escaped newlines
                print(f"💡 {explanation}")
                
            else:
                print(f"Unknown response type: {response_type}")
                print(f"Content: {content}")
                
            print("="*60)
            
        except ValueError as e:
            # JSON parsing failed - fall back to raw response display
            print("⚠️  Analysis format issue detected - displaying raw response...")
            # Fallback to raw response display
            print("\n" + "="*60)
            print("🤖 AI ANALYSIS (raw format)")
            print("-" * 60)
            print(llm_response)
            print("="*60)
        except Exception as e:
            print(f"❌ Error displaying analysis: {e}")
            print(f"💌 Please report to: {COPSIT_SUPPORT_EMAIL}")
            print(f"Raw response: {llm_response}")
    
    def interactive_prompt(self):
        
        while True:
            # Check if shutdown was requested by signal handler
            if self.shutdown_requested:
                break
            
            # Reset conversation cancellation flag for new interactions
            prev_cancelled = self.conversation_cancelled
            self.conversation_cancelled = False

            # If previous conversation was cancelled, clear any buffered input
            if prev_cancelled:
                try:
                    import termios
                    termios.tcflush(sys.stdin, termios.TCIFLUSH)
                except:
                    pass  # Not all platforms support termios

            try:
                user_input = prompt(
                    "copsit> ",
                    history=self.history,
                    auto_suggest=AutoSuggestFromHistory(),
                    key_bindings=self.key_bindings,
                    completer=self.command_completer
                )
                
                if user_input.lower() in ['exit', 'quit']:
                    print("Goodbye!")
                    break

                # Handle slash commands
                if user_input.strip() == '/memory':
                    self._display_memory_dump()
                    continue

                if user_input.strip():
                    # Check if user selected a numbered next step
                    if user_input.strip() in ['1', '2', '3'] and self.last_next_steps:
                        step_index = int(user_input.strip()) - 1
                        if 0 <= step_index < len(self.last_next_steps):
                            # Expand the number to the full next step text
                            expanded_input = self.last_next_steps[step_index]
                            print(f"🔍 Investigating: {expanded_input}")
                            # Clear next steps after use
                            self.last_next_steps = []
                            self.send_query_to_backend(expanded_input)
                        else:
                            print(f"❌ Invalid selection. Please choose 1-{len(self.last_next_steps)} or describe your investigation.")
                            continue
                    else:
                        # User provided custom input - clear next steps and send as-is
                        if self.last_next_steps:
                            self.last_next_steps = []
                        self.send_query_to_backend(user_input)

                    # If conversation was cancelled, ensure clean terminal state for next prompt
                    if self.conversation_cancelled:
                        print()  # Print newline to reset terminal state
                        sys.stdout.flush()
                    
            except KeyboardInterrupt:
                # This should be handled by signal handler now, but keep as fallback
                print("\nGoodbye!")
                break
            except EOFError:
                print("\nGoodbye!")
                break


def show_banner():
    """Display application banner"""
    print("=" * 60)
    print(f"🗃️  Copsit Oracle DBA Assistant {VERSION}")
    print("=" * 60)
    print(f"🌐 Website: {COPSIT_WEBSITE}")
    print(f"📧 Support & Feature requests: {COPSIT_SUPPORT_EMAIL}")
    print("=" * 60)
    print("💡 Safe Diagnostic Tool: Analyzes your database with read-only queries.")
    print("   You maintain full control - review and execute all recommendations")
    print("   using your Oracle DBA account.")
    print("=" * 60)

def interactive_connection_setup():
    """Interactive setup when no command line arguments provided"""
    print("Welcome! Let's set up your Oracle database connection.")
    print()
    
    try:
        # Get connection parameters interactively
        host = input("Oracle host (e.g. localhost, 192.168.1.100): ").strip()
        if not host:
            print("❌ Host is required")
            return None
            
        port_input = input("Oracle port [1521]: ").strip()
        port = int(port_input) if port_input else 1521
        
        service = input("Oracle service name (e.g. xe, orcl, cdb1): ").strip()
        if not service:
            print("❌ Service name is required")
            return None
            
        user = input("Oracle username: ").strip()
        if not user:
            print("❌ Username is required")
            return None
        
        print()
        return {
            'host': host,
            'port': port,
            'service': service,
            'user': user
        }
        
    except KeyboardInterrupt:
        print("\n\n👋 Cancelled by user")
        return None
    except ValueError as e:
        print(f"❌ Invalid port number: {e}")
        return None
    except Exception as e:
        print(f"❌ Error during setup: {e}")
        return None

def pause_for_windows():
    """Pause before exit on Windows to prevent console from disappearing"""
    if sys.platform.startswith('win'):
        try:
            input("\nPress Enter to exit...")
        except:
            pass

def main():
    parser = argparse.ArgumentParser(
        description="Copsit Oracle DBA Assistant - AI-powered database analysis and troubleshooting",
        epilog="""
Environment Variables:
  COPSIT_BACKEND_URL       Backend API URL (default: https://app.copsit.com)
  ORACLE_CLIENT_LIB_DIR    Oracle Instant Client library path (for Oracle 11.2 compatibility)
  TNS_ADMIN                Oracle network configuration directory

Examples:
  copsit connect --host localhost --port 1521 --service xe --user scott
  ORACLE_CLIENT_LIB_DIR=/opt/oracle/instantclient copsit connect --host 192.168.56.103 --port 1521 --service db1 --user system
  
For more information: https://dba.copsit.com
Support: support@copsit.com
        """,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=True
    )
    
    # Add version argument
    parser.add_argument('--version', action='version', version=f'Copsit {VERSION}')
    subparsers = parser.add_subparsers(dest='command', help='Available commands', required=False)
    
    connect_parser = subparsers.add_parser(
        'connect', 
        help='Connect to Oracle database',
        description="Connect to Oracle database with AI assistance",
        epilog="""
Connection Process:
  1. Attempts thin client connection (Oracle 12.1+)
  2. Automatically switches to thick client for Oracle 11.2 compatibility
  3. Uses environment variables for Oracle client configuration

Oracle 11.2 Setup:
  1. Install Oracle Instant Client
  2. Set ORACLE_CLIENT_LIB_DIR environment variable
  3. Install libaio system dependency (Linux)

Examples:
  # Basic connection (Oracle 12.1+)
  copsit connect --host localhost --port 1521 --service xe --user scott
  
  # Oracle 11.2 with custom client path
  export ORACLE_CLIENT_LIB_DIR=/opt/oracle/instantclient
  copsit connect --host 192.168.56.103 --port 1521 --service db1 --user system
  
  # Enterprise setup with TNS configuration
  export TNS_ADMIN=/etc/oracle/network/admin
  copsit connect --host prod-db --port 1521 --service PROD --user dba_user
        """,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    connect_parser.add_argument('--host', required=True, help='Oracle database hostname or IP address')
    connect_parser.add_argument('--port', type=int, default=1521, help='Oracle database port number (default: 1521)')
    connect_parser.add_argument('--service', required=True, help='Oracle service name')
    connect_parser.add_argument('--user', required=True, help='Oracle database username')
    connect_parser.add_argument('--password', type=str, help='Oracle database password (required with --request for silent mode)')
    connect_parser.add_argument('--request', type=str, help='Execute request in silent mode (non-interactive, requires --password)')

    # Handle case where no arguments provided (double-click on Windows)
    if len(sys.argv) == 1:
        # No arguments - use interactive mode

        show_banner()
        connection_params = interactive_connection_setup()
        if not connection_params:
            pause_for_windows()
            sys.exit(1)

        client = CopsitClient()
        try:
            connection_success = client.connect_command(
                connection_params['host'],
                connection_params['port'],
                connection_params['service'],
                connection_params['user']
            )
            if connection_success:
                client.interactive_prompt()
            else:
                print("❌ Connection failed. Please check your credentials and try again.")
                pause_for_windows()
                sys.exit(1)
        except Exception as e:
            print(f"❌ Unexpected error: {e}")
            print(f"💌 Need help? Contact: {COPSIT_SUPPORT_EMAIL}")
            pause_for_windows()
            sys.exit(1)
    
    else:
        # Arguments provided - use command line mode
        try:
            args = parser.parse_args()

            if not args.command:
                parser.print_help()
                pause_for_windows()
                sys.exit(1)

            client = CopsitClient()

            if args.command == 'connect':
                # Validate silent mode requirements
                if args.request and not args.password:
                    print("❌ Error: --password is required when using --request (silent mode)")
                    print("💡 Usage: copsit connect --host <host> --service <service> --user <user> --password <password> --request '<your request>'")
                    pause_for_windows()
                    sys.exit(1)

                # Silent mode: execute request and exit
                if args.request:
                    client.silent_mode = True
                    connection_success = client.connect_command(args.host, args.port, args.service, args.user, args.password)
                    if not connection_success:
                        print("❌ Connection failed.")
                        sys.exit(1)

                    try:
                        # Execute the request
                        client.send_query_to_backend(args.request)
                        sys.exit(0)
                    except Exception as e:
                        print(f"❌ Error executing request: {e}")
                        sys.exit(1)

                # Interactive mode
                else:
                    show_banner()
                    connection_success = client.connect_command(args.host, args.port, args.service, args.user, args.password)
                    if connection_success:
                        client.interactive_prompt()
                    else:
                        print("❌ Connection failed.")
                        pause_for_windows()
                        sys.exit(1)
                    
        except SystemExit as e:
            if e.code != 0:
                pause_for_windows()
            raise
        except Exception as e:
            print(f"❌ Unexpected error: {e}")
            print(f"💌 Need help? Contact: {COPSIT_SUPPORT_EMAIL}")
            pause_for_windows()
            sys.exit(1)


if __name__ == "__main__":
    main()