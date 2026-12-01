from typing import Dict, Any, List, Tuple, Optional
import json
import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

@dataclass
class AssessmentResult:
    """Result of an assessment check."""
    passed: bool
    criteria_name: str
    failure_reason: Optional[str] = None
    raw_response: Optional[str] = None

class AssessmentCriteria:
    """Base class for assessment criteria."""
    
    def __init__(self, name: str):
        self.name = name
    
    def assess(self, response: str) -> AssessmentResult:
        """Assess the response against this criteria."""
        raise NotImplementedError

class JSONParsabilityAssessment(AssessmentCriteria):
    """Assesses whether the response is valid JSON with required fields."""
    
    def __init__(self):
        super().__init__("json_parsability")
        self.required_fields = ["content", "next_step", "metadata"]
    
    def assess(self, response: str) -> AssessmentResult:
        """Check if response is valid JSON with required fields."""
        try:
            # Remove markdown code blocks if present
            cleaned_response = response.strip()
            if cleaned_response.startswith("```json"):
                cleaned_response = cleaned_response[7:]
            if cleaned_response.endswith("```"):
                cleaned_response = cleaned_response[:-3]
            cleaned_response = cleaned_response.strip()
            
            # Parse JSON
            parsed = json.loads(cleaned_response)
            
            # Validate required fields
            missing_fields = [field for field in self.required_fields if field not in parsed]
            if missing_fields:
                return AssessmentResult(
                    passed=False,
                    criteria_name=self.name,
                    failure_reason=f"Missing required fields: {missing_fields}",
                    raw_response=response
                )
            
            # Validate field types
            if not isinstance(parsed.get("next_step"), str):
                return AssessmentResult(
                    passed=False,
                    criteria_name=self.name,
                    failure_reason="Field 'next_step' must be a string",
                    raw_response=response
                )
            
            # Content can be either string (for responses) or list (for SQL queries)
            content = parsed.get("content")
            if not isinstance(content, (str, list)):
                return AssessmentResult(
                    passed=False,
                    criteria_name=self.name,
                    failure_reason="Field 'content' must be a string or list",
                    raw_response=response
                )
            
            
            if not isinstance(parsed.get("metadata"), dict):
                return AssessmentResult(
                    passed=False,
                    criteria_name=self.name,
                    failure_reason="Field 'metadata' must be a dictionary",
                    raw_response=response
                )
            
            return AssessmentResult(
                passed=True,
                criteria_name=self.name
            )
            
        except json.JSONDecodeError as e:
            return AssessmentResult(
                passed=False,
                criteria_name=self.name,
                failure_reason=f"Invalid JSON: {str(e)}",
                raw_response=response
            )
        except Exception as e:
            return AssessmentResult(
                passed=False,
                criteria_name=self.name,
                failure_reason=f"Assessment error: {str(e)}",
                raw_response=response
            )

class StopReasonAssessment(AssessmentCriteria):
    """Assesses whether the LLM stopped for acceptable reasons."""
    
    def __init__(self):
        super().__init__("stop_reason")
    
    def assess(self, response: str, stop_reason: str = None) -> AssessmentResult:
        """Check if stop_reason indicates successful completion."""
        if stop_reason is None:
            return AssessmentResult(
                passed=False,
                criteria_name=self.name,
                failure_reason="stop_reason not provided for assessment",
                raw_response=response
            )
        
        # Acceptable stop reasons
        if stop_reason == "end_turn":
            return AssessmentResult(
                passed=True,
                criteria_name=self.name
            )
        
        # Failed stop reasons
        if stop_reason == "max_tokens":
            return AssessmentResult(
                passed=False,
                criteria_name=self.name,
                failure_reason="Response exceeded maximum token limit",
                raw_response=response
            )
        
        # Other stop reasons (model_context_window_exceeded, stop_sequence, etc.)
        if stop_reason in ["model_context_window_exceeded", "stop_sequence"]:
            return AssessmentResult(
                passed=False,
                criteria_name=self.name,
                failure_reason=f"Unexpected stop reason: {stop_reason}",
                raw_response=response
            )
        
        # Unknown stop reason - fail safe
        return AssessmentResult(
            passed=False,
            criteria_name=self.name,
            failure_reason=f"Unknown stop reason: {stop_reason}",
            raw_response=response
        )

class LLMOutputAssessor:
    """Main assessor that runs all criteria checks."""
    
    def __init__(self, max_resubmissions: int = 5, max_output_tokens: int = 5000):
        self.criteria: List[AssessmentCriteria] = []
        self.max_resubmissions = max_resubmissions
        self.max_output_tokens = max_output_tokens
        
        # Add default criteria
        self.add_criteria(JSONParsabilityAssessment())
        self.add_criteria(StopReasonAssessment())
    
    def add_criteria(self, criteria: AssessmentCriteria):
        """Add a new assessment criteria."""
        self.criteria.append(criteria)
    
    def assess(self, response: str, stop_reason: str = None) -> Tuple[bool, List[AssessmentResult]]:
        """
        Assess the response against all criteria.
        
        Args:
            response: The LLM response text
            stop_reason: The stop_reason from the LLM response
            
        Returns:
            Tuple of (all_passed, list_of_results)
        """
        results = []
        all_passed = True
        
        for criteria in self.criteria:
            try:
                # Pass stop_reason to StopReasonAssessment, ignore for others
                if isinstance(criteria, StopReasonAssessment):
                    result = criteria.assess(response, stop_reason)
                else:
                    result = criteria.assess(response)
                
                results.append(result)
                if not result.passed:
                    all_passed = False
                    logger.warning(f"Assessment failed for {criteria.name}: {result.failure_reason}")
            except Exception as e:
                logger.error(f"Error running assessment {criteria.name}: {str(e)}")
                results.append(AssessmentResult(
                    passed=False,
                    criteria_name=criteria.name,
                    failure_reason=f"Assessment exception: {str(e)}",
                    raw_response=response
                ))
                all_passed = False
        
        return all_passed, results
    
    def should_resubmit(self, current_attempt: int) -> bool:
        """Check if we should attempt another resubmission."""
        return current_attempt < self.max_resubmissions
    
    def generate_assessment_hint(self, failed_results: List[AssessmentResult]) -> str:
        """Generate assessment hint based on failed criteria."""
        hints = []
        
        for result in failed_results:
            if not result.passed:
                if result.criteria_name == "stop_reason" and "maximum token limit" in result.failure_reason:
                    hints.append(f"max_tokens exceeded {self.max_output_tokens}, please regenerate smaller response to fit {self.max_output_tokens} tokens")
                elif result.criteria_name == "stop_reason":
                    hints.append(f"Unexpected stop condition: {result.failure_reason}. Please complete your response properly.")
                elif result.criteria_name == "json_parsability":
                    hints.append(f"JSON parsing failed: {result.failure_reason}. Ensure valid JSON format with required fields: content, next_step, metadata")
                else:
                    hints.append(f"{result.criteria_name} failed: {result.failure_reason}")
        
        return "; ".join(hints) if hints else "Multiple assessment criteria failed, please regenerate following system rules"