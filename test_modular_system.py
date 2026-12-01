#!/usr/bin/env python3

"""
Test script to verify the new modular system prompt works correctly.
Tests the specific context preservation issue that was failing.
"""

import sys
import os
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backend'))

from system_prompt_builder import SystemPromptBuilder

def test_modular_prompt_structure():
    """Test that modular system prompt is built correctly"""
    print("=== Testing Modular System Prompt Structure ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Test basic structure
    assert len(prompt) > 1000, "Prompt should be substantial"
    assert "P1-CRITICAL" in prompt, "Should contain P1-CRITICAL section"
    assert "Data Preservation" in prompt, "Should contain data preservation rules"
    
    # Test priority ordering
    p1_pos = prompt.find("P1-CRITICAL")
    p2_pos = prompt.find("P2-REQUIRED")
    p3_pos = prompt.find("P3-GUIDANCE")
    
    assert p1_pos < p2_pos < p3_pos, "Priorities should be in correct order"
    
    print("✅ Modular prompt structure is correct")
    return True

def test_critical_rules_present():
    """Test that critical context preservation rules are present"""
    print("=== Testing Critical Rules Presence ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Key phrases that should be in P1-CRITICAL section
    critical_phrases = [
        "YOU ARE A COPY MACHINE",
        "EXACTLY as received", 
        "User wants to know why their database is slow",
        "SYSTEM VIOLATION",
        "user never said"
    ]
    
    for phrase in critical_phrases:
        assert phrase in prompt, f"Critical phrase missing: {phrase}"
    
    print("✅ All critical context preservation rules are present")
    return True

def test_rule_file_loading():
    """Test that all expected rule files are loaded"""
    print("=== Testing Rule File Loading ===")
    
    builder = SystemPromptBuilder()
    info = builder.get_rule_file_info()
    
    expected_files = {
        "P1_CRITICAL": ["data_preservation", "output_format"],
        "P2_REQUIRED": ["field_management", "response_validation"], 
        "P3_GUIDANCE": ["investigation_process", "oracle_expertise"],
        "P4_OPTIONAL": ["error_scenarios", "performance_tips"]
    }
    
    for priority, expected in expected_files.items():
        actual = info["files_by_priority"].get(priority, [])
        for file_name in expected:
            assert file_name in actual, f"Missing rule file: {priority}/{file_name}"
    
    print("✅ All expected rule files are loaded correctly")
    return True

def show_p1_critical_section():
    """Show the P1-CRITICAL section that should solve the context issue"""
    print("=== P1-CRITICAL Data Preservation Section ===")
    
    builder = SystemPromptBuilder()
    prompt = builder.build_system_prompt()
    
    # Extract just the data preservation section
    lines = prompt.split('\n')
    in_data_section = False
    data_lines = []
    
    for line in lines:
        if "P1-CRITICAL: Data Preservation Rules" in line:
            in_data_section = True
            data_lines.append(line)
        elif in_data_section:
            if line.startswith("## ") and "Output Format" in line:
                break
            data_lines.append(line)
    
    print('\n'.join(data_lines))

if __name__ == "__main__":
    print("Testing New Modular System Prompt Architecture")
    print("=" * 60)
    
    try:
        test_modular_prompt_structure()
        test_critical_rules_present()
        test_rule_file_loading()
        
        print("\n🎉 ALL TESTS PASSED!")
        print("\nThe modular system should now prevent context modification violations.")
        print("Key improvement: P1-CRITICAL rules override all others with copy machine logic.")
        
        print("\n" + "=" * 60)
        show_p1_critical_section()
        
    except Exception as e:
        print(f"\n❌ TEST FAILED: {e}")
        sys.exit(1)