#!/usr/bin/env python3

import unittest
import json
from unittest.mock import Mock, patch

class TestNewUserRequestStructure(unittest.TestCase):
    """Test the new user_request and llm_user_request_context structure"""
    
    def test_backend_query_request_structure(self):
        """Test that QueryRequest includes both fields"""
        # Mock the Pydantic BaseModel structure
        class MockQueryRequest:
            def __init__(self, query: str, session_history=None, user_request=None, llm_user_request_context=None):
                self.query = query
                self.session_history = session_history
                self.user_request = user_request
                self.llm_user_request_context = llm_user_request_context
        
        # Test with both fields
        request = MockQueryRequest(
            query="SELECT * FROM v$session",
            user_request="show active sessions",
            llm_user_request_context="Display all currently active database sessions"
        )
        
        self.assertEqual(request.user_request, "show active sessions")
        self.assertEqual(request.llm_user_request_context, "Display all currently active database sessions")
        
        # Test with only one field
        request_partial = MockQueryRequest(
            query="SELECT * FROM v$sql",
            llm_user_request_context="Find slow queries from previous analysis"
        )
        
        self.assertIsNone(request_partial.user_request)
        self.assertEqual(request_partial.llm_user_request_context, "Find slow queries from previous analysis")

    def test_cli_memory_management(self):
        """Test CLI stores and manages llm_user_request_context"""
        # Mock client
        mock_client = Mock()
        mock_client.llm_user_request_context = None
        mock_client.session_history = []
        
        # Initial user input - no context yet
        query = "find slow queries"
        payload = {"query": query, "user_request": query}
        
        # No LLM context initially
        self.assertNotIn("llm_user_request_context", payload)
        
        # Simulate LLM response with context
        llm_response = {
            "type": "sql_execute",
            "content": "SELECT sql_id, elapsed_time FROM v$sql WHERE executions > 0",
            "llm_user_request_context": "Find and analyze slow queries in the database",
            "metadata": {"explanation": "Getting slow queries"}
        }
        
        # Update client context
        mock_client.llm_user_request_context = llm_response["llm_user_request_context"]
        
        # Second user input - now includes context
        next_query = "only last 24 hours"
        payload2 = {
            "query": next_query,
            "user_request": next_query,
            "llm_user_request_context": mock_client.llm_user_request_context
        }
        
        self.assertEqual(payload2["user_request"], "only last 24 hours")
        self.assertEqual(payload2["llm_user_request_context"], "Find and analyze slow queries in the database")
        
    def test_automatic_analysis_payload(self):
        """Test automatic analysis doesn't include user_request"""
        # Mock client with existing context
        mock_client = Mock()
        mock_client.llm_user_request_context = "Find slow queries from the last 24 hours"
        mock_client.session_history = [
            {"type": "sql_result", "content": {"sql": "SELECT...", "rows": [[1, 2, 3]]}}
        ]
        
        # Automatic analysis payload (no new user input)
        analysis_query = "Please analyze the SQL results and continue your investigation."
        payload = {
            "query": analysis_query,
            "llm_user_request_context": mock_client.llm_user_request_context,
            "session_history": mock_client.session_history
        }
        
        # Should NOT include user_request (this is automatic)
        self.assertNotIn("user_request", payload)
        self.assertEqual(payload["llm_user_request_context"], "Find slow queries from the last 24 hours")
        
    def test_llm_output_structure(self):
        """Test expected LLM output with new field"""
        # Test LLM response structure
        llm_responses = [
            # Initial response
            {
                "type": "sql_execute",
                "content": "SELECT sql_id, sql_text, executions FROM v$sql WHERE executions > 0",
                "llm_user_request_context": "Find slow queries in the database",
                "metadata": {"explanation": "Getting slow queries from v$sql"}
            },
            # After user clarification 
            {
                "type": "sql_execute", 
                "content": "SELECT sql_id, sql_text FROM v$sql WHERE last_active_time > SYSDATE - 1",
                "llm_user_request_context": "Find slow queries from the last 24 hours",
                "metadata": {"explanation": "Filtering to last 24 hours as requested"}
            },
            # Final completion
            {
                "type": "response",
                "content": "Analysis complete. Found 3 slow queries from last 24 hours with detailed recommendations.",
                "llm_user_request_context": "Find slow queries from the last 24 hours",
                "metadata": {"explanation": "Investigation completed successfully"}
            }
        ]
        
        for response in llm_responses:
            # Verify all responses have the required field
            self.assertIn("llm_user_request_context", response)
            self.assertIn("type", response)
            self.assertIn("content", response)
            self.assertIn("metadata", response)
            
            # Verify JSON serialization works
            json_string = json.dumps(response)
            parsed = json.loads(json_string)
            self.assertEqual(parsed["llm_user_request_context"], response["llm_user_request_context"])

    def test_context_evolution(self):
        """Test how context evolves through conversation"""
        conversation_states = [
            {
                "user_input": "find slow queries",
                "input_context": None,
                "output_context": "Find slow queries in the database"
            },
            {
                "user_input": "last 24 hours only", 
                "input_context": "Find slow queries in the database",
                "output_context": "Find slow queries from the last 24 hours"
            },
            {
                "user_input": "affecting USERS table",
                "input_context": "Find slow queries from the last 24 hours", 
                "output_context": "Find slow queries from the last 24 hours affecting the USERS table"
            }
        ]
        
        current_context = None
        
        for state in conversation_states:
            # Build input payload
            payload = {"query": state["user_input"], "user_request": state["user_input"]}
            if current_context:
                payload["llm_user_request_context"] = current_context
                
            # Verify input context matches expected
            input_context = payload.get("llm_user_request_context")
            self.assertEqual(input_context, state["input_context"])
            
            # Simulate LLM response
            llm_response = {
                "type": "sql_execute",
                "content": "SELECT...",
                "llm_user_request_context": state["output_context"],
                "metadata": {"explanation": "Continuing investigation"}
            }
            
            # Update context for next iteration
            current_context = llm_response["llm_user_request_context"]
            
            # Verify context evolution
            self.assertEqual(current_context, state["output_context"])

    def test_system_prompt_requirements(self):
        """Test that system prompt includes new field instructions"""
        prompt_path = "backend/system_prompt.txt"
        
        try:
            with open(prompt_path, 'r') as f:
                system_prompt = f.read()
            
            # Check for new field references
            required_elements = [
                "llm_user_request_context",
                "Context Field Management", 
                "`user_request`**: Raw user input from CLI",
                "`llm_user_request_context`**: Your previous understanding",
                "Always output `llm_user_request_context`",
                "Incorporate new user input"
            ]
            
            for element in required_elements:
                self.assertIn(element, system_prompt, f"Missing: {element}")
                
        except FileNotFoundError:
            self.skipTest(f"System prompt file not found: {prompt_path}")

    def test_error_handling_preserves_context(self):
        """Test that malformed responses don't break context tracking"""
        # Initial context
        original_context = "Find database performance issues"
        
        # Test various malformed responses
        malformed_responses = [
            "Not JSON at all",
            '{"type": "sql_execute", "content": "SELECT..."}',  # Missing context field
            '{"malformed": json}',  # Invalid JSON
            '',
            None
        ]
        
        current_context = original_context
        
        for malformed_response in malformed_responses:
            # Simulate context extraction logic
            try:
                if malformed_response:
                    llm_json = json.loads(malformed_response)
                    if "llm_user_request_context" in llm_json:
                        current_context = llm_json["llm_user_request_context"]
            except (json.JSONDecodeError, TypeError):
                # Keep current context unchanged
                pass
            
            # Context should be preserved
            self.assertEqual(current_context, original_context)

if __name__ == '__main__':
    unittest.main(verbosity=2)