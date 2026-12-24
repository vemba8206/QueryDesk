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
    return max(1, (len(text) + 3) // 4)

def split_block(block: Block, max_tokens: int):
    limit = max_tokens * 4
    for paragraph in block.text.split('\n\n'):
        if len(paragraph) <= limit:
            if paragraph.strip(): yield Block(paragraph.strip(), block.page_number, block.slide_number, block.section_title, block.metadata)
            continue
        sentences = re.split(r'(?<=[.!?])\s+', paragraph)
        buffer = ''
        for sentence in sentences:
            while len(sentence) > limit:
                if buffer: yield Block(buffer, block.page_number, block.slide_number, block.section_title, block.metadata); buffer = ''
                yield Block(sentence[:limit], block.page_number, block.slide_number, block.section_title, block.metadata)
                sentence = sentence[limit:]
            if len(buffer) + len(sentence) + 1 > limit and buffer:
                yield Block(buffer, block.page_number, block.slide_number, block.section_title, block.metadata); buffer = ''
            buffer = (buffer + ' ' + sentence).strip()
        if buffer: yield Block(buffer, block.page_number, block.slide_number, block.section_title, block.metadata)

def chunk(extraction: Extraction, target: int = 600, overlap: int = 100, maximum: int = 800) -> list[Chunk]:
    if not 0 <= overlap < target <= maximum: raise ValueError('Invalid chunk settings')
    pieces = [part for block in extraction.blocks for part in split_block(block, maximum - overlap)]
    result = []; current: list[Block] = []
    def flush():
        if not current: return
        text = '\n\n'.join(p.text for p in current)
        first = current[0]
        result.append(Chunk(len(result), text, estimate_tokens(text), first.page_number, first.slide_number, first.section_title, first.metadata))
    for part in pieces:
        if current and (estimate_tokens('\n\n'.join(p.text for p in current) + '\n\n' + part.text) > target or (current[-1].page_number, current[-1].slide_number, current[-1].section_title) != (part.page_number, part.slide_number, part.section_title)):
            previous = current[-1]
            flush(); current = []
            if previous.page_number == part.page_number and previous.slide_number == part.slide_number and previous.section_title == part.section_title:
                tail = previous.text[-overlap * 4:].strip()
                if tail and tail != part.text: current.append(Block(tail, previous.page_number, previous.slide_number, previous.section_title, previous.metadata))
        current.append(part)
    flush()
    if any(c.token_count > maximum for c in result): raise ValueError('Chunk exceeds maximum token estimate')
    return result
