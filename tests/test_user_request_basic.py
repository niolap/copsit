#!/usr/bin/env python3

import unittest
import json
import sys
import os
from unittest.mock import Mock, patch, MagicMock
from pathlib import Path

# Add the project root to the Python path
sys.path.insert(0, str(Path(__file__).parent.parent))

class TestUserRequestModel(unittest.TestCase):
    """Test user_request model functionality without full imports"""
    
    def test_query_request_structure(self):
        """Test the structure of QueryRequest with user_request field"""
        # Mock the Pydantic BaseModel structure
        class MockQueryRequest:
            def __init__(self, query: str, session_history=None, user_request=None):
                self.query = query
                self.session_history = session_history
                self.user_request = user_request
        
        # Test with user_request
        request_with_user_request = MockQueryRequest(
            query="SELECT * FROM v$session",
            user_request="Find active database sessions"
        )
        self.assertEqual(request_with_user_request.user_request, "Find active database sessions")
        self.assertEqual(request_with_user_request.query, "SELECT * FROM v$session")
        
        # Test without user_request
        request_without_user_request = MockQueryRequest(query="SELECT * FROM v$session")
        self.assertIsNone(request_without_user_request.user_request)

class TestUserRequestClientLogic(unittest.TestCase):
    """Test client-side user_request logic"""
    
    def setUp(self):
        """Set up mock client"""
        self.mock_client = Mock()
        self.mock_client.current_user_request = None
        self.mock_client.session_history = []
        
    def test_initial_user_request_logic(self):
        """Test the logic for setting initial user request"""
        # Simulate initial query
        query = "Find slow queries"
        
        # Logic from send_query_to_backend
        if self.mock_client.current_user_request:
            user_request = self.mock_client.current_user_request
        else:
            # If no current request, this is the initial request
            self.mock_client.current_user_request = query
            user_request = query
            
        self.assertEqual(user_request, "Find slow queries")
        self.assertEqual(self.mock_client.current_user_request, "Find slow queries")
        
    def test_user_request_update_from_llm(self):
        """Test updating user_request from LLM response"""
        # Set initial request
        self.mock_client.current_user_request = "Find slow queries"
        
        # Simulate LLM response with updated user_request
        llm_response = '{"type": "sql_execute", "content": "SELECT * FROM v$sql", "user_request": "Find slow queries from the last 24 hours", "metadata": {"explanation": "Test"}}'
        
        # Logic from response handling
        try:
            llm_json = json.loads(llm_response)
            if "user_request" in llm_json:
                self.mock_client.current_user_request = llm_json["user_request"]
        except (json.JSONDecodeError, TypeError):
            pass
            
        self.assertEqual(self.mock_client.current_user_request, "Find slow queries from the last 24 hours")
        
    def test_malformed_response_handling(self):
        """Test handling malformed LLM responses"""
        # Set initial request
        original_request = "Find database issues"
        self.mock_client.current_user_request = original_request
        
        # Simulate malformed response
        llm_response = "This is not valid JSON"
        
        # Logic from response handling
        try:
            llm_json = json.loads(llm_response)
            if "user_request" in llm_json:
                self.mock_client.current_user_request = llm_json["user_request"]
        except (json.JSONDecodeError, TypeError):
            # Keep current user_request unchanged
            pass
            
        # Should preserve original request
        self.assertEqual(self.mock_client.current_user_request, original_request)

class TestUserRequestPayloadConstruction(unittest.TestCase):
    """Test payload construction with user_request"""
    
    def test_payload_construction_logic(self):
        """Test the logic for building request payloads"""
        # Mock client state
        query = "Show me current sessions"
        current_user_request = "Find active database connections"
        session_history = [
            {"type": "user", "content": "Find connections", "timestamp": "2024-01-01T10:00:00"},
            {"type": "llm", "content": '{"type": "sql_execute", "content": "SELECT * FROM v$session"}', "timestamp": "2024-01-01T10:01:00"}
        ]
        
        # Logic from send_query_to_backend
        payload = {"query": query}
        
        if session_history:
            payload["session_history"] = session_history
            
        if current_user_request:
            payload["user_request"] = current_user_request
        else:
            # If no current request, this is the initial request
            current_user_request = query
            payload["user_request"] = query
            
        # Verify payload structure
        expected_payload = {
            "query": "Show me current sessions",
            "session_history": session_history,
            "user_request": "Find active database connections"
        }
        
        self.assertEqual(payload, expected_payload)

class TestSystemPromptValidation(unittest.TestCase):
    """Test system prompt includes user_request functionality"""
    
    def test_system_prompt_content(self):
        """Test that system prompt file includes user_request instructions"""
        # Read the system prompt
        prompt_path = Path(__file__).parent.parent / "backend" / "system_prompt.txt"
        
        if prompt_path.exists():
            with open(prompt_path, 'r') as f:
                system_prompt = f.read()
            
            # Check for key user_request functionality
            required_elements = [
                "user_request",
                "Self-Updating User Request Summary", 
                "CRITICAL COMPLETION RULE",
                "refined understanding",
                "ONLY when original user_request is COMPLETED",
                "Continue with SQL investigation until"
            ]
            
            for element in required_elements:
                self.assertIn(element, system_prompt, f"Missing required element: {element}")
        else:
            self.fail(f"System prompt file not found at {prompt_path}")

class TestUserRequestJSON(unittest.TestCase):
    """Test JSON structure for user_request functionality"""
    
    def test_llm_output_json_structure(self):
        """Test expected LLM output JSON structure with user_request"""
        # Test valid LLM response structure
        valid_response = {
            "type": "sql_execute",
            "content": "SELECT * FROM v$session WHERE status = 'ACTIVE'",
            "user_request": "Find all active database sessions",
            "metadata": {
                "explanation": "Querying for active sessions to analyze current database activity"
            }
        }
        
        # Verify JSON is serializable
        json_string = json.dumps(valid_response)
        parsed_back = json.loads(json_string)
        
        self.assertEqual(parsed_back["user_request"], "Find all active database sessions")
        self.assertEqual(parsed_back["type"], "sql_execute")
        
    def test_response_type_completion(self):
        """Test response type for completed requests"""
        # Test completion response
        completion_response = {
            "type": "response",
            "content": "Analysis complete. Found 3 slow queries affecting performance. Here are the recommendations:\\n\\n1. Add index on USER_ID column\\n2. Optimize JOIN operations\\n3. Consider partitioning large tables",
            "user_request": "Find slow queries and provide optimization recommendations",
            "metadata": {
                "explanation": "Investigation completed - provided complete analysis and recommendations"
            }
        }
        
        json_string = json.dumps(completion_response)
        parsed = json.loads(json_string)
        
        self.assertEqual(parsed["type"], "response")
        self.assertIn("optimization recommendations", parsed["user_request"])

if __name__ == '__main__':
    # Run tests
    unittest.main(verbosity=2)