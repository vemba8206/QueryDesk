"""Structure-aware chunks. Token counts are conservative estimates, not model counts."""
from dataclasses import dataclass
import re
from services.extractor import Block, Extraction

@dataclass
class Chunk:
    chunk_index: int
    content: str
    token_count: int
    page_number: int | None
    slide_number: int | None
    section_title: str | None
    metadata: dict

def estimate_tokens(text: str) -> int:
    # An intentionally conservative budget: non-ASCII text can use many more
    # tokens per character than English prose.
    units = sum(4 if ord(character) > 127 else 1 for character in text)
    return max(1, (units + 3) // 4)


def split_by_budget(text: str, max_tokens: int):
    start = 0; units = 0; budget = max_tokens * 4
    for position, character in enumerate(text):
        weight = 4 if ord(character) > 127 else 1
        if units + weight > budget:
            yield text[start:position]
            start = position; units = 0
        units += weight
    if start < len(text): yield text[start:]

def split_block(block: Block, max_tokens: int):
    for paragraph in block.text.split('\n\n'):
        if estimate_tokens(paragraph) <= max_tokens:
            if paragraph.strip(): yield Block(paragraph.strip(), block.page_number, block.slide_number, block.section_title, block.metadata)
            continue
        sentences = re.split(r'(?<=[.!?])\s+', paragraph)
        buffer = ''
        for sentence in sentences:
            if estimate_tokens(sentence) > max_tokens:
                if buffer: yield Block(buffer, block.page_number, block.slide_number, block.section_title, block.metadata); buffer = ''
                pending = ''
                for fragment in split_by_budget(sentence, max_tokens):
                    if pending: yield Block(pending, block.page_number, block.slide_number, block.section_title, block.metadata)
                    pending = fragment
                sentence = pending
            if estimate_tokens(buffer + ' ' + sentence) > max_tokens and buffer:
                yield Block(buffer, block.page_number, block.slide_number, block.section_title, block.metadata); buffer = ''
            buffer = (buffer + ' ' + sentence).strip()
        if buffer: yield Block(buffer, block.page_number, block.slide_number, block.section_title, block.metadata)

def iter_chunks(blocks, target: int = 600, overlap: int = 100, maximum: int = 800):
    if not 0 <= overlap < target <= maximum: raise ValueError('Invalid chunk settings')
    pieces = (part for block in blocks for part in split_block(block, maximum - overlap))
    current: list[Block] = []; index = 0
    def flush():
        if not current: return
        text = '\n\n'.join(p.text for p in current)
        first = current[0]
        result = Chunk(index, text, estimate_tokens(text), first.page_number, first.slide_number, first.section_title, first.metadata)
        if result.token_count > maximum: raise ValueError('Chunk exceeds maximum token estimate')
        return result
    for part in pieces:
        if current and (estimate_tokens('\n\n'.join(p.text for p in current) + '\n\n' + part.text) > target or (current[-1].page_number, current[-1].slide_number, current[-1].section_title) != (part.page_number, part.slide_number, part.section_title)):
            previous = current[-1]
            ready = flush()
            if ready:
                yield ready
                index += 1
            current = []
            if previous.page_number == part.page_number and previous.slide_number == part.slide_number and previous.section_title == part.section_title:
                available = max(0, maximum * 4 - len(part.text) - 2)
                tail = previous.text[-min(overlap * 4, available):].strip() if available else ''
                while tail and estimate_tokens(tail + '\n\n' + part.text) > maximum:
                    tail = tail[len(tail) // 2:].strip()
                if tail and tail != part.text: current.append(Block(tail, previous.page_number, previous.slide_number, previous.section_title, previous.metadata))
        current.append(part)
    ready = flush()
    if ready: yield ready


def chunk(extraction: Extraction, target: int = 600, overlap: int = 100, maximum: int = 800) -> list[Chunk]:
    return list(iter_chunks(extraction.blocks, target, overlap, maximum))
