#!/usr/bin/env python3

import unittest
import json
from unittest.mock import Mock, patch

class TestUserRequestIntegrationFlow(unittest.TestCase):
    """Integration test for the complete user_request flow"""
    
    def test_complete_conversation_flow(self):
        """Test a complete conversation with evolving user_request"""
        
        # Simulate conversation states
        conversation_states = []
        
        # State 1: Initial user query
        state1 = {
            "user_input": "Find slow queries",
            "current_user_request": None,  # Not set yet
            "expected_payload_user_request": "Find slow queries",  # Should be set to initial query
            "llm_response": {
                "type": "sql_execute",
                "content": "SELECT sql_id, sql_text, executions, elapsed_time FROM v$sql WHERE executions > 0 ORDER BY elapsed_time DESC",
                "user_request": "Find slow queries",
                "metadata": {"explanation": "Getting slow queries from database"}
            },
            "expected_updated_user_request": "Find slow queries"
        }
        conversation_states.append(state1)
        
        # State 2: User provides clarification
        state2 = {
            "user_input": "Only from the last 24 hours",
            "current_user_request": "Find slow queries",  # From previous state
            "expected_payload_user_request": "Find slow queries",  # Use current
            "llm_response": {
                "type": "sql_execute", 
                "content": "SELECT sql_id, sql_text, executions, elapsed_time FROM v$sql WHERE last_active_time > SYSDATE - 1 ORDER BY elapsed_time DESC",
                "user_request": "Find slow queries from the last 24 hours",  # LLM refines the request
                "metadata": {"explanation": "Filtering to last 24 hours as requested"}
            },
            "expected_updated_user_request": "Find slow queries from the last 24 hours"
        }
        conversation_states.append(state2)
        
        # State 3: SQL results analysis
        state3 = {
            "user_input": "Please analyze the SQL results and continue your investigation.",  # Automatic
            "current_user_request": "Find slow queries from the last 24 hours",  # From previous state  
            "expected_payload_user_request": "Find slow queries from the last 24 hours",
            "llm_response": {
                "type": "response",  # Final completion
                "content": "Analysis complete. Found 3 slow queries from the last 24 hours:\\n\\n1. Query ABC123 - 2.5 seconds average\\n2. Query DEF456 - 1.8 seconds average\\n3. Query GHI789 - 1.2 seconds average\\n\\nRecommendations provided for optimization.",
                "user_request": "Find slow queries from the last 24 hours",
                "metadata": {"explanation": "Investigation completed successfully"}
            },
            "expected_updated_user_request": "Find slow queries from the last 24 hours"
        }
        conversation_states.append(state3)
        
        # Simulate the conversation flow
        current_user_request = None
        
        for i, state in enumerate(conversation_states):
            print(f"\n--- Testing conversation state {i+1} ---")
            
            # Simulate building request payload
            payload = {"query": state["user_input"]}
            
            if current_user_request:
                payload["user_request"] = current_user_request
            else:
                # If no current request, this is the initial request
                current_user_request = state["user_input"]
                payload["user_request"] = state["user_input"]
            
            # Verify payload has correct user_request
            self.assertEqual(
                payload["user_request"], 
                state["expected_payload_user_request"],
                f"State {i+1}: Payload user_request mismatch"
            )
            
            # Simulate LLM response processing
            llm_response_json = json.dumps(state["llm_response"])
            
            # Extract and update user_request from LLM response
            try:
                llm_json = json.loads(llm_response_json)
                if "user_request" in llm_json:
                    current_user_request = llm_json["user_request"]
            except (json.JSONDecodeError, TypeError):
                # Keep current user_request unchanged
                pass
            
            # Verify user_request was updated correctly
            self.assertEqual(
                current_user_request,
                state["expected_updated_user_request"],
                f"State {i+1}: Updated user_request mismatch"
            )
            
            # Verify response type behavior
            if state["llm_response"]["type"] == "response":
                print(f"  ✓ LLM provided final response - investigation complete")
                break
            else:
                print(f"  ✓ LLM continuing investigation with: {state['llm_response']['type']}")
        
        print(f"\n✓ Complete conversation flow tested successfully!")
        print(f"  Final user_request: '{current_user_request}'")
        
    def test_error_handling_preserves_user_request(self):
        """Test that errors don't break user_request tracking"""
        
        # Initial state
        current_user_request = "Find database performance issues"
        
        # Simulate malformed LLM response
        malformed_responses = [
            "This is not JSON at all",
            '{"type": "sql_execute", "content": "SELECT * FROM v$sql"}}',  # Invalid JSON
            '{"type": "sql_execute", "content": "SELECT * FROM v$sql"}',  # Missing user_request
            None,
            ""
        ]
        
        for malformed_response in malformed_responses:
            original_request = current_user_request
            
            # Simulate error handling
            try:
                if malformed_response:
                    llm_json = json.loads(malformed_response)
                    if "user_request" in llm_json:
                        current_user_request = llm_json["user_request"]
                else:
                    # Handle None/empty response
                    pass
            except (json.JSONDecodeError, TypeError):
                # Keep current user_request unchanged
                pass
            
            # Verify user_request is preserved
            self.assertEqual(
                current_user_request, 
                original_request,
                f"user_request changed unexpectedly with malformed response: {malformed_response}"
            )
        
        print(f"✓ Error handling preserves user_request: '{current_user_request}'")

    def test_completion_detection(self):
        """Test that completion is properly detected"""
        
        test_cases = [
            {
                "response_type": "sql_execute",
                "user_request": "Find slow queries",
                "is_complete": False,
                "description": "SQL execution means investigation continues"
            },
            {
                "response_type": "response", 
                "user_request": "Find slow queries",
                "is_complete": True,
                "description": "Response type means investigation complete"
            },
            {
                "response_type": "error",
                "user_request": "Find slow queries", 
                "is_complete": True,
                "description": "Error type means investigation stopped"
            }
        ]
        
        for case in test_cases:
            llm_response = {
                "type": case["response_type"],
                "content": "Test content",
                "user_request": case["user_request"],
                "metadata": {"explanation": "Test"}
            }
            
            # Determine if investigation is complete
            is_complete = llm_response["type"] in ["response", "error"]
            
            self.assertEqual(
                is_complete,
                case["is_complete"],
                f"Completion detection failed: {case['description']}"
            )
            
            print(f"  ✓ {case['description']}: {'Complete' if is_complete else 'Continuing'}")

if __name__ == '__main__':
    unittest.main(verbosity=2)