#!/usr/bin/env python3

"""
Test script for the strengthened SQL formatting rules in P1-CRITICAL section.
Tests that the system prompt now has explicit rules to prevent multi-line SQL in JSON.
"""

import os
import sys
import json
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backend'))

from system_prompt_builder import SystemPromptBuilder

def test_sql_formatting_rules_present():
    """Test that strengthened SQL formatting rules are in P1-CRITICAL"""
    print("=== Testing SQL Formatting Rules ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Test that SQL formatting rules are present
    required_elements = [
        "CRITICAL SQL FORMATTING FOR JSON COMPATIBILITY",
        "SINGLE CONTINUOUS LINE",
        "USE SPACES instead of line breaks", 
        "BREAKS JSON parsing",
        "SQL STATEMENTS MUST BE SINGLE LINE",
        "Multi-line SQL = Invalid JSON = System failure"
    ]
    
    for element in required_elements:
        assert element in prompt, f"Missing SQL formatting rule: {element}"
    
    print("✅ All strengthened SQL formatting rules are present")
    return True

def test_violation_examples_present():
    """Test that explicit violation examples are included"""
    print("=== Testing Violation Examples ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Test that violation examples are present
    violation_examples = [
        "❌ FORBIDDEN - Multi-line SQL",
        "❌ This BREAKS JSON parsing:",
        "✅ This works perfectly:",
        "SYSTEM VIOLATION - Multi-line SQL"
    ]
    
    for example in violation_examples:
        assert example in prompt, f"Missing violation example: {example}"
    
    print("✅ All violation examples are present")
    return True

def test_p1_critical_precedence():
    """Test that SQL formatting rules are in P1-CRITICAL (highest precedence)"""
    print("=== Testing P1-CRITICAL Precedence ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Find positions of key sections
    p1_start = prompt.find("🔴 P1-CRITICAL RULES")
    p2_start = prompt.find("🟡 P2-REQUIRED RULES")
    sql_formatting = prompt.find("CRITICAL SQL FORMATTING")
    
    assert p1_start != -1, "P1-CRITICAL section not found"
    assert p2_start != -1, "P2-REQUIRED section not found"
    assert sql_formatting != -1, "SQL formatting section not found"
    
    # Ensure SQL formatting is in P1-CRITICAL section
    assert p1_start < sql_formatting < p2_start, "SQL formatting rules must be in P1-CRITICAL section"
    
    print("✅ SQL formatting rules are correctly placed in P1-CRITICAL section")
    return True

def simulate_fixed_scenario():
    """Simulate how the new rules should prevent the JSON parsing error"""
    print("=== Simulating Fixed Scenario ===")
    
    print("BEFORE (failing JSON):")
    failing_json = '''{
  "type": "sql_execute",
  "content": "SELECT col1, col2
FROM table1 
WHERE condition",
  "llm_user_request_context": "User wants to know why their database is slow"
}'''
    
    try:
        json.loads(failing_json)
        print("  ❌ Should have failed JSON parsing")
    except json.JSONDecodeError as e:
        print(f"  ✅ Correctly fails JSON parsing: {e}")
    
    print("\nAFTER (with new P1-CRITICAL rules):")
    fixed_json = '''{
  "type": "sql_execute",
  "content": "SELECT col1, col2 FROM table1 WHERE condition",
  "llm_user_request_context": "User wants to know why their database is slow"
}'''
    
    try:
        parsed = json.loads(fixed_json)
        print("  ✅ Valid JSON parsing successful")
        print(f"  ✅ SQL content: {parsed['content']}")
    except json.JSONDecodeError as e:
        print(f"  ❌ Should have passed JSON parsing: {e}")

def show_key_improvements():
    """Show the key improvements in SQL formatting rules"""
    print("=== Key SQL Formatting Improvements ===")
    
    improvements = [
        "🔴 P1-CRITICAL placement - overrides all other formatting guidance",
        "🚨 Explicit JSON compatibility warnings with emojis",
        "✅/❌ Clear examples of correct vs incorrect SQL formatting", 
        "🎯 Specific rule: 'USE SPACES instead of line breaks'",
        "⚠️ System failure warnings: 'Multi-line SQL = Invalid JSON'",
        "📝 Multiple reinforcement points across P1-CRITICAL and P2-REQUIRED",
        "🔍 JSON validation examples showing parsing failures"
    ]
    
    for improvement in improvements:
        print(f"  {improvement}")
    
    print(f"\n🎯 The strengthened rules should prevent the LLM from generating:")
    print(f"  ❌ Multi-line SQL that breaks JSON parsing")
    print(f"  ❌ Invalid control characters in JSON strings")
    print(f"  ❌ Literal line breaks inside SQL content field")

if __name__ == "__main__":
    print("Testing Strengthened SQL Formatting Rules (Option 1)")
    print("=" * 60)
    
    try:
        test_sql_formatting_rules_present()
        test_violation_examples_present()  
        test_p1_critical_precedence()
        
        print("\n🎉 ALL SQL FORMATTING RULE TESTS PASSED!")
        
        print("\n" + "=" * 60)
        simulate_fixed_scenario()
        
        print("\n" + "=" * 60)
        show_key_improvements()
        
        print(f"\n✅ The LLM should now follow single-line SQL rules due to:")
        print(f"  🔴 P1-CRITICAL precedence (overrides all other rules)")
        print(f"  🚨 Explicit JSON compatibility warnings") 
        print(f"  📝 Multiple violation examples with visual markers")
        print(f"  ⚠️ System failure consequence warnings")
        
    except Exception as e:
        print(f"\n❌ SQL FORMATTING RULE TEST FAILED: {e}")
        sys.exit(1)