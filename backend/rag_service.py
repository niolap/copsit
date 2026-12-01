import os
import logging
from typing import List, Dict, Optional

logger = logging.getLogger(__name__)

class RAGService:
    def __init__(self):
        # RAG service disabled - embeddings removed
        logger.info("RAG service initialized (embeddings disabled)")
    
    def query_context(self, query: str, max_results: int = 3) -> List[Dict]:
        """
        Query RAG context for the given query string
        
        Args:
            query: The user query to search for relevant context
            max_results: Maximum number of context documents to return
            
        Returns:
            Empty list - embeddings disabled
        """
        logger.debug(f"RAG query skipped (embeddings disabled): {query[:50]}...")
        return []
    
    def query_error_context(self, error_message: str) -> List[Dict]:
        """
        Query RAG context specifically for SQL error correction
        
        Args:
            error_message: The SQL error message to extract keywords from
            
        Returns:
            Empty list - embeddings disabled
        """
        logger.debug(f"RAG error context skipped (embeddings disabled)")
        return []
    
    def health_check(self) -> Dict:
        """
        Check RAG service health and return status information
        
        Returns:
            Dictionary with health status - embeddings disabled
        """
        return {
            "status": "disabled",
            "embeddings_dir": "N/A",
            "embeddings_exist": False,
            "collection_count": 0,
            "message": "RAG service disabled - embeddings removed"
        }

# Global RAG service instance
rag_service = RAGService()