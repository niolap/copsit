#!/usr/bin/env python3

"""
Test script for the new option selection handling rules in P1-CRITICAL section.
Tests that the system prompt now includes rules for descriptive option context updates.
"""

import os
import sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backend'))

from system_prompt_builder import SystemPromptBuilder

def test_option_selection_rules_present():
    """Test that option selection handling rules are in P1-CRITICAL"""
    print("=== Testing Option Selection Rules ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Test that option selection rules are present
    required_elements = [
        "OPTION SELECTION HANDLING",
        "Look at session history",
        "Find the full description",
        "Update context** with the complete action",
        "not just \"option N\"",
        "Future interactions won't know what \"option 2\" means"
    ]
    
    for element in required_elements:
        assert element in prompt, f"Missing option selection rule: {element}"
    
    print("✅ All option selection handling rules are present")
    return True

def test_option_selection_examples():
    """Test that detailed option selection examples are included"""
    print("=== Testing Option Selection Examples ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Test that examples are present
    example_elements = [
        "CORRECT Option Selection Context",
        "WRONG Option Selection Context", 
        "Context Evolution Rules for Options",
        "chose to review indexes",
        "chose to optimize table scans",
        "Never just say \"chose option N\""
    ]
    
    for element in example_elements:
        assert element in prompt, f"Missing option selection example: {element}"
    
    print("✅ All option selection examples are present")
    return True

def simulate_option_selection_scenarios():
    """Simulate how the new rules should handle option selection"""
    print("=== Simulating Option Selection Scenarios ===")
    
    print("SCENARIO 1: Database Performance Options")
    print("Previous LLM Response: '1. Check missing indexes 2. Review query logic 3. Consider rewriting'")
    print("User Input: 'do 2'")
    print("Expected Context: 'User wants to know why database is slow and chose to review the query logic and see if it can be simplified or optimized'")
    print("❌ WRONG: 'User wants to know why database is slow and chose option 2'")
    
    print("\nSCENARIO 2: SQL Optimization Options")
    print("Previous LLM Response: '1. Fix SQL_ID abc123 2. Optimize table scans 3. Add missing indexes'")
    print("User Input: '1'")
    print("Expected Context: 'User wants to know why database is slow and chose to fix SQL_ID abc123'")
    print("❌ WRONG: 'User wants to know why database is slow and chose option 1'")
    
    print("\nSCENARIO 3: Resource Analysis Options")
    print("Previous LLM Response: '1. Review wait events 2. Check system resources 3. Analyze lock contention'")
    print("User Input: 'do 3'")
    print("Expected Context: 'User wants to know why database is slow and chose to analyze lock contention'")
    print("❌ WRONG: 'User wants to know why database is slow and chose option 3'")

def test_context_evolution_rules():
    """Test that context evolution rules are properly defined"""
    print("=== Testing Context Evolution Rules ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Test context evolution elements
    evolution_rules = [
        "Base Intent**: Keep original user request",
        "Add Choice**: Include full description",
        "Future Reference**: Context is self-contained",
        "No Generic Numbers**: Never just say"
    ]
    
    for rule in evolution_rules:
        assert rule in prompt, f"Missing context evolution rule: {rule}"
    
    print("✅ All context evolution rules are present")
    return True

def show_key_improvements():
    """Show the key improvements in option selection handling"""
    print("=== Key Option Selection Improvements ===")
    
    improvements = [
        "🎯 P1-CRITICAL placement - option handling overrides other rules",
        "📋 Session history lookup requirement for option descriptions",
        "📝 Full descriptive context instead of generic 'option N'",
        "🔍 Detailed examples showing correct vs incorrect handling",
        "⚠️ Explicit warnings about future context problems",
        "🎛️ Context evolution rules for meaningful option tracking",
        "🔗 Self-contained context for future reference"
    ]
    
    for improvement in improvements:
        print(f"  {improvement}")
    
    print(f"\n🎯 The LLM should now generate meaningful context like:")
    print(f"  ✅ 'User wants to know why database is slow and chose to check missing indexes'")
    print(f"  ✅ 'User wants to fix performance and chose to review query logic'")
    print(f"  ❌ NOT: 'User wants to know why database is slow and chose option 2'")

if __name__ == "__main__":
    print("Testing Option Selection Handling Rules")
    print("=" * 60)
    
    try:
        test_option_selection_rules_present()
        test_option_selection_examples()
        test_context_evolution_rules()
        
        print("\n🎉 ALL OPTION SELECTION TESTS PASSED!")
        
        print("\n" + "=" * 60)
        simulate_option_selection_scenarios()
        
        print("\n" + "=" * 60)
        show_key_improvements()
        
        print(f"\n✅ The LLM should now handle option selection correctly by:")
        print(f"  🔍 Looking at session history for option descriptions")
        print(f"  📝 Including full descriptive actions in context")
        print(f"  🎯 Creating self-contained, meaningful context")
        print(f"  ⚠️ Never using generic 'chose option N' format")
        
    except Exception as e:
        print(f"\n❌ OPTION SELECTION TEST FAILED: {e}")
        sys.exit(1)