#!/usr/bin/env python3

import unittest
import json
import sys
import os
from unittest.mock import Mock, patch, MagicMock
from pathlib import Path

# Add the project root to the Python path so we can import our modules
sys.path.insert(0, str(Path(__file__).parent.parent))

# Import the modules we want to test
from backend.main import CopsitBackend, QueryRequest
import copsit

class TestUserRequestBackend(unittest.TestCase):
    """Test backend user_request functionality"""
    
    def setUp(self):
        """Set up test fixtures"""
        self.backend = CopsitBackend()
        
    def test_query_request_model_includes_user_request(self):
        """Test that QueryRequest model includes user_request field"""
        # Test with user_request
        request_with_user_request = QueryRequest(
            query="SELECT * FROM v$session",
            user_request="Find active database sessions"
        )
        self.assertEqual(request_with_user_request.user_request, "Find active database sessions")
        
        # Test without user_request (should default to None)
        request_without_user_request = QueryRequest(query="SELECT * FROM v$session")
        self.assertIsNone(request_without_user_request.user_request)
        
    @patch('backend.main.anthropic.Anthropic')
    def test_process_query_includes_user_request_in_context(self, mock_anthropic):
        """Test that process_query includes user_request in LLM context"""
        # Mock the Anthropic client
        mock_client = Mock()
        mock_response = Mock()
        mock_response.content = [Mock(text='{"type": "response", "content": "Test response", "user_request": "Test request", "metadata": {"explanation": "Test"}}')]
        mock_client.messages.create.return_value = mock_response
        mock_anthropic.return_value = mock_client
        
        # Reinitialize backend with mocked client
        self.backend = CopsitBackend()
        
        # Test query with user_request
        query = "SELECT * FROM v$session"
        user_request = "Find active database sessions"
        
        result = self.backend.process_query(
            query=query,
            session_history=None,
            client_ip="127.0.0.1",
            user_request=user_request
        )
        
        # Verify that the messages passed to Claude include user_request context
        call_args = mock_client.messages.create.call_args
        messages = call_args.kwargs.get('messages', [])
        self.assertTrue(len(messages) > 0)
        
        # Check if user_request is included in the message content
        message_content = messages[0]['content']
        self.assertIn(user_request, message_content)
        self.assertIn("Original user request:", message_content)

class TestUserRequestClient(unittest.TestCase):
    """Test client-side user_request functionality"""
    
    def setUp(self):
        """Set up test fixtures"""
        # Create a mock client without actual Oracle connection
        with patch('copsit.FileHistory'), \
             patch('copsit.Path.mkdir'), \
             patch('copsit.Path.touch'):
            self.client = copsit.CopsitClient()
    
    def test_client_initializes_user_request_tracking(self):
        """Test that client initializes user_request tracking"""
        self.assertIsNone(self.client.current_user_request)
        
    @patch('copsit.requests.post')
    def test_initial_user_request_sets_current_request(self, mock_post):
        """Test that initial user query sets current_user_request"""
        # Mock successful response
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "response": '{"type": "sql_execute", "content": "SELECT * FROM v$session", "user_request": "Find active database sessions", "metadata": {"explanation": "Test"}}'
        }
        mock_post.return_value = mock_response
        
        query = "Find active database sessions"
        self.client.send_query_to_backend(query)
        
        # Check that current_user_request is set to the initial query
        self.assertEqual(self.client.current_user_request, query)
        
        # Check that payload includes user_request
        call_args = mock_post.call_args
        payload = call_args.kwargs.get('json', {})
        self.assertEqual(payload.get('user_request'), query)
        
    @patch('copsit.requests.post')
    def test_user_request_updates_from_llm_response(self, mock_post):
        """Test that user_request updates from LLM response"""
        # Set initial user request
        self.client.current_user_request = "Find slow queries"
        
        # Mock LLM response with updated user_request
        updated_request = "Find slow queries from the last 24 hours"
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "response": f'{{"type": "sql_execute", "content": "SELECT * FROM v$sql", "user_request": "{updated_request}", "metadata": {{"explanation": "Test"}}}}'
        }
        mock_post.return_value = mock_response
        
        # Send a follow-up query
        self.client.send_query_to_backend("Show me last 24 hours")
        
        # Check that current_user_request was updated from LLM response
        self.assertEqual(self.client.current_user_request, updated_request)
        
    @patch('copsit.requests.post')
    def test_malformed_llm_response_preserves_user_request(self, mock_post):
        """Test that malformed LLM response doesn't break user_request tracking"""
        # Set initial user request
        original_request = "Find database issues"
        self.client.current_user_request = original_request
        
        # Mock malformed LLM response
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "response": "This is not valid JSON"
        }
        mock_post.return_value = mock_response
        
        # Send query
        self.client.send_query_to_backend("Continue investigation")
        
        # Check that current_user_request is preserved
        self.assertEqual(self.client.current_user_request, original_request)
        
    @patch('copsit.requests.post')
    def test_sql_analysis_includes_user_request(self, mock_post):
        """Test that SQL result analysis includes user_request"""
        # Set current user request
        self.client.current_user_request = "Find performance issues"
        
        # Mock response for analysis request
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "response": '{"type": "response", "content": "Analysis complete", "user_request": "Find performance issues", "metadata": {"explanation": "Test"}}'
        }
        mock_post.return_value = mock_response
        
        # Trigger SQL analysis
        self.client._send_sql_results_for_analysis()
        
        # Check that the request includes user_request
        call_args = mock_post.call_args
        payload = call_args.kwargs.get('json', {})
        self.assertEqual(payload.get('user_request'), "Find performance issues")

class TestUserRequestSystemPrompt(unittest.TestCase):
    """Test system prompt includes user_request instructions"""
    
    def test_system_prompt_includes_user_request_instructions(self):
        """Test that system prompt includes user_request management instructions"""
        # Read the system prompt
        prompt_path = Path(__file__).parent.parent / "backend" / "system_prompt.txt"
        with open(prompt_path, 'r') as f:
            system_prompt = f.read()
        
        # Check for key user_request functionality
        self.assertIn("user_request", system_prompt)
        self.assertIn("Self-Updating User Request Summary", system_prompt)
        self.assertIn("CRITICAL COMPLETION RULE", system_prompt)
        self.assertIn("refined understanding", system_prompt)
        
        # Check for response type restrictions
        self.assertIn('ONLY when original user_request is COMPLETED', system_prompt)
        self.assertIn('Continue with SQL investigation until', system_prompt)

class TestUserRequestFlowIntegration(unittest.TestCase):
    """Test end-to-end user_request flow"""
    
    def setUp(self):
        """Set up integration test fixtures"""
        # Mock external dependencies
        self.patches = [
            patch('copsit.FileHistory'),
            patch('copsit.Path.mkdir'),
            patch('copsit.Path.touch'),
            patch('backend.main.anthropic.Anthropic'),
            patch('copsit.requests.post')
        ]
        
        self.mocks = {}
        for p in self.patches:
            mock = p.start()
            self.mocks[p.attribute] = mock
            
        # Setup client
        self.client = copsit.CopsitClient()
        
        # Setup backend 
        self.backend = CopsitBackend()
        
    def tearDown(self):
        """Clean up patches"""
        for p in self.patches:
            p.stop()
    
    def test_complete_user_request_evolution_flow(self):
        """Test complete flow of user_request evolution"""
        # Mock Anthropic responses simulating conversation evolution
        responses = [
            # Initial query response
            '{"type": "sql_execute", "content": "SELECT * FROM v$sql WHERE executions > 0", "user_request": "Find slow queries", "metadata": {"explanation": "Getting slow queries"}}',
            # After user clarification
            '{"type": "sql_execute", "content": "SELECT * FROM v$sql WHERE last_active_time > SYSDATE - 1", "user_request": "Find slow queries from the last 24 hours", "metadata": {"explanation": "Narrowing to last 24 hours"}}',
            # Final response
            '{"type": "response", "content": "Found 3 slow queries from last 24 hours. Query analysis complete.", "user_request": "Find slow queries from the last 24 hours", "metadata": {"explanation": "Investigation complete"}}'
        ]
        
        # Mock HTTP responses
        mock_responses = []
        for response_text in responses:
            mock_resp = Mock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"response": response_text}
            mock_responses.append(mock_resp)
        
        self.mocks['post'].side_effect = mock_responses
        
        # Simulate conversation flow
        # 1. Initial user query
        self.client.send_query_to_backend("Find slow queries")
        self.assertEqual(self.client.current_user_request, "Find slow queries")
        
        # 2. User provides clarification
        self.client.send_query_to_backend("Last 24 hours only")
        self.assertEqual(self.client.current_user_request, "Find slow queries from the last 24 hours")
        
        # 3. Final analysis (should keep refined request)
        self.client._send_sql_results_for_analysis()
        self.assertEqual(self.client.current_user_request, "Find slow queries from the last 24 hours")
        
        # Verify all requests included appropriate user_request
        calls = self.mocks['post'].call_args_list
        
        # First call - initial query sets user_request
        self.assertEqual(calls[0].kwargs['json']['user_request'], "Find slow queries")
        
        # Second call - uses previous user_request, gets updated
        self.assertEqual(calls[1].kwargs['json']['user_request'], "Find slow queries")
        
        # Third call - uses refined user_request
        self.assertEqual(calls[2].kwargs['json']['user_request'], "Find slow queries from the last 24 hours")

class TestUserRequestValidation(unittest.TestCase):
    """Test user_request validation and edge cases"""
    
    def test_empty_user_request_handling(self):
        """Test handling of empty or None user_request"""
        # Test QueryRequest with empty string
        request = QueryRequest(query="SELECT 1", user_request="")
        self.assertEqual(request.user_request, "")
        
        # Test QueryRequest with None
        request = QueryRequest(query="SELECT 1", user_request=None)
        self.assertIsNone(request.user_request)
        
    def test_long_user_request_handling(self):
        """Test handling of very long user_request strings"""
        long_request = "Find slow queries " * 100  # Very long string
        request = QueryRequest(query="SELECT 1", user_request=long_request)
        self.assertEqual(request.user_request, long_request)
        
    def test_special_characters_in_user_request(self):
        """Test handling of special characters in user_request"""
        special_request = "Find queries with 'special' chars & symbols like @#$%"
        request = QueryRequest(query="SELECT 1", user_request=special_request)
        self.assertEqual(request.user_request, special_request)

if __name__ == '__main__':
    # Create test suite
    test_classes = [
        TestUserRequestBackend,
        TestUserRequestClient, 
        TestUserRequestSystemPrompt,
        TestUserRequestFlowIntegration,
        TestUserRequestValidation
    ]
    
    suite = unittest.TestSuite()
    for test_class in test_classes:
        tests = unittest.TestLoader().loadTestsFromTestCase(test_class)
        suite.addTests(tests)
    
    # Run tests
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    
    # Exit with appropriate code
    sys.exit(0 if result.wasSuccessful() else 1)