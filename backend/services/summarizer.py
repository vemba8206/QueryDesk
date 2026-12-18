from services.rag import generate


def summarize(text: str) -> str:
    return generate(text, "Summarize this document with headings for Main subject, Key points, Important information, and a brief Conclusion where applicable. Base every claim on the document.")
