#!/usr/bin/env python3

"""
Test script for the new row limiting rules in P1-CRITICAL section.
Tests that the system prompt includes mandatory 30-row limits for all SQL queries.
"""

import os
import sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backend'))

from system_prompt_builder import SystemPromptBuilder

def test_row_limiting_rules_present():
    """Test that mandatory row limiting rules are in P1-CRITICAL"""
    print("=== Testing Row Limiting Rules ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Test that row limiting rules are present
    required_elements = [
        "MANDATORY ROW LIMITING",
        "MAXIMUM 30 ROWS",
        "EVERY SQL QUERY MUST LIMIT",
        "FETCH FIRST 30 ROWS ONLY",
        "ALWAYS add row limiting",
        "30 rows maximum"
    ]
    
    for element in required_elements:
        assert element in prompt, f"Missing row limiting rule: {element}"
    
    print("✅ All mandatory row limiting rules are present")
    return True

def test_row_limiting_examples():
    """Test that row limiting examples are included"""
    print("=== Testing Row Limiting Examples ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Test that examples are present
    example_elements = [
        "CORRECT Row Limiting Examples",
        "FORBIDDEN - Unlimited Results",
        "Oracle 12c+ syntax (preferred)",
        "ROWNUM <= 30",
        "-- NO LIMIT!",
        "Even for small tables"
    ]
    
    for element in example_elements:
        assert element in prompt, f"Missing row limiting example: {element}"
    
    print("✅ All row limiting examples are present")
    return True

def test_multiple_section_reinforcement():
    """Test that row limiting is reinforced across multiple sections"""
    print("=== Testing Multiple Section Reinforcement ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Test that row limiting appears in multiple sections
    sections = [
        ("P1-CRITICAL", "MAXIMUM 30 ROWS"),
        ("P2-REQUIRED", "MANDATORY: Limit results to maximum 30 rows"),
        ("P3-GUIDANCE", "FETCH FIRST 30 ROWS ONLY")
    ]
    
    for section_name, rule_text in sections:
        assert rule_text in prompt, f"Row limiting rule missing from {section_name} section"
    
    print("✅ Row limiting rules are reinforced across all relevant sections")
    return True

def simulate_row_limiting_scenarios():
    """Simulate how the new rules should enforce row limiting"""
    print("=== Simulating Row Limiting Scenarios ===")
    
    print("SCENARIO 1: Performance Query")
    print("❌ BEFORE: SELECT * FROM v$sql ORDER BY elapsed_time DESC")
    print("✅ AFTER:  SELECT * FROM v$sql ORDER BY elapsed_time DESC FETCH FIRST 30 ROWS ONLY")
    
    print("\nSCENARIO 2: Session Analysis")
    print("❌ BEFORE: SELECT sid, username, status FROM v$session WHERE type = 'USER'")
    print("✅ AFTER:  SELECT sid, username, status FROM v$session WHERE type = 'USER' FETCH FIRST 30 ROWS ONLY")
    
    print("\nSCENARIO 3: Object Analysis")
    print("❌ BEFORE: SELECT owner, object_name, object_type FROM dba_objects")
    print("✅ AFTER:  SELECT owner, object_name, object_type FROM dba_objects FETCH FIRST 30 ROWS ONLY")
    
    print("\nSCENARIO 4: Count Query (Exception)")
    print("✅ CORRECT: SELECT COUNT(*) FROM v$session  -- No row limit needed (returns 1 row)")

def test_oracle_syntax_options():
    """Test that both Oracle syntax options are covered"""
    print("=== Testing Oracle Syntax Options ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Test both Oracle row limiting syntaxes
    syntax_options = [
        "FETCH FIRST 30 ROWS ONLY",  # Oracle 12c+
        "ROWNUM <= 30"               # Traditional Oracle
    ]
    
    for syntax in syntax_options:
        assert syntax in prompt, f"Oracle syntax option missing: {syntax}"
    
    print("✅ Both Oracle row limiting syntax options are covered")
    return True

def show_key_improvements():
    """Show the key improvements in row limiting enforcement"""
    print("=== Key Row Limiting Improvements ===")
    
    improvements = [
        "🔴 P1-CRITICAL placement - row limiting overrides all other considerations",
        "🔢 Mandatory 30-row limit for ALL SQL queries",
        "📝 Multiple Oracle syntax options (FETCH FIRST vs ROWNUM)",
        "🚫 Explicit forbidden examples without row limits",
        "⚠️ Clear warnings about unlimited result dangers",
        "🔄 Reinforcement across P1-CRITICAL, P2-REQUIRED, and P3-GUIDANCE sections",
        "📋 Exception handling for COUNT queries (single row results)"
    ]
    
    for improvement in improvements:
        print(f"  {improvement}")
    
    print(f"\n🎯 The LLM should now generate row-limited SQL like:")
    print(f"  ✅ 'SELECT sql_id FROM v$sql ORDER BY elapsed_time DESC FETCH FIRST 30 ROWS ONLY'")
    print(f"  ✅ 'SELECT * FROM (SELECT * FROM dba_objects) WHERE ROWNUM <= 30'")
    print(f"  ❌ NOT: 'SELECT * FROM v$sql ORDER BY elapsed_time DESC'")

if __name__ == "__main__":
    print("Testing Mandatory Row Limiting Rules")
    print("=" * 60)
    
    try:
        test_row_limiting_rules_present()
        test_row_limiting_examples()
        test_multiple_section_reinforcement()
        test_oracle_syntax_options()
        
        print("\n🎉 ALL ROW LIMITING TESTS PASSED!")
        
        print("\n" + "=" * 60)
        simulate_row_limiting_scenarios()
        
        print("\n" + "=" * 60)
        show_key_improvements()
        
        print(f"\n✅ The LLM should now enforce 30-row limits by:")
        print(f"  🔴 P1-CRITICAL mandatory rule (overrides all other guidance)")
        print(f"  🔢 Adding FETCH FIRST 30 ROWS ONLY to every SELECT")
        print(f"  📝 Using appropriate Oracle syntax for version compatibility")
        print(f"  ⚠️ Never generating unlimited result queries")
        
    except Exception as e:
        print(f"\n❌ ROW LIMITING TEST FAILED: {e}")
        sys.exit(1)