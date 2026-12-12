"""
Resume parser interface for different parsing strategies.

This module defines the abstract interface that all resume parsers must implement,
allowing us to swap between rule-based and LLM-based parsers.
"""

from abc import ABC, abstractmethod
from typing import List, Optional

from jobconnect.api.schemas import CandidateProfile


class ResumeParser(ABC):
    """
    Abstract interface for resume parsers.

    Implementations:
    - RuleBasedParser: Deterministic keyword/pattern matching
    - BedrockLLMParser: LLM on Amazon Bedrock, with rule-based fallback
    """

    # True for parsers that can also use pictures of the pages (two-column PDFs)
    accepts_page_images = False

    @abstractmethod
    def parse(self, text: str, page_images: Optional[List[bytes]] = None) -> CandidateProfile:
        """
        Parse resume text into structured CandidateProfile.

        Args:
            text: Resume text extracted from PDF/DOCX/TXT
            page_images: PNG pictures of the pages, for parsers that accept them

        Returns:
            CandidateProfile with extracted fields

        Raises:
            ExtractionError: If parsing fails
        """
        pass

    @property
    @abstractmethod
    def parser_type(self) -> str:
        """
        Return parser type identifier.

        Returns:
            String identifying parser type (e.g., "rule_based", "bedrock_llm")
        """
        pass
