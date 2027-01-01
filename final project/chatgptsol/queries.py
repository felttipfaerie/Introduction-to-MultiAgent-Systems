"""Build provider queries from the approved question or fixed comparison prompts."""
import re


def question_query(source, wording):
    if source == "arXiv sample":
        return "Fixed sample"
    if source == "Semantic Scholar":
        return wording

    # Phrase alternatives keep the search anchored to the question without
    # requiring every concept to occur in an indexed title or abstract.
    parts = re.split(r"\b(?:how|what|why|which|who|when|where|does|do|did|is|are|was|were|"
                     r"the|an|a|of|to|on|in|for|with|among|and|or|by|from|between|as|"
                     r"using|affects?|influences?|impacts?|effects?|relates?)\b|[?,.;:!]", wording, flags=re.I)
    phrases = [" ".join(re.findall(r"[\w+#-]+", part)) for part in parts]
    phrases = list(dict.fromkeys(p for p in phrases if p)) or [wording.replace('"', "").strip()]
    if source == "arXiv":
        return " OR ".join(f'all:"{phrase}"' for phrase in phrases)
    if source == "OpenAlex":
        return " OR ".join(f'"{phrase}"' for phrase in phrases)
    raise ValueError(f"Unknown search source: {source}")


def comparison_query(source, concepts):
    """Preserve the fixed Boolean queries used by the source comparison."""
    groups = [tuple(term.strip() for term in concept.split("|")) for concept in concepts]
    if source == "Semantic Scholar":
        return " + ".join("(" + " | ".join(f'"{term}"' for term in group) + ")" for group in groups)
    if source == "arXiv":
        return " AND ".join("(" + " OR ".join(f'all:"{term}"' for term in group) + ")" for group in groups)
    if source == "OpenAlex":
        return " AND ".join("(" + " OR ".join(f'"{term}"' for term in group) + ")" for group in groups)
    raise ValueError(f"Unknown search source: {source}")
