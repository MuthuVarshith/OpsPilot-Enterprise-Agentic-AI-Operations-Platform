# Document search

## Adding a document

1. **Extract.** PDF, TXT and MD, decided by content as well as by name. Encrypted and scanned PDFs are refused with a reason.
2. **Clean.** Unicode is normalised, hyphenated words are rejoined, and headers and footers that repeat on most pages are removed.
3. **Split.** By heading, then paragraph, then sentence, to about 220 tokens and at most 340. Each passage keeps its heading path and page number.
4. **Embed.** `BAAI/bge-small-en-v1.5` runs locally through Sentence Transformers. No text leaves the machine.
5. **Save.** A file with the same name becomes a new version. Only the current version is searched. The same content twice is refused.

## Changing the embedding model

Vectors belong to an index generation: model, vector size and pipeline version. After a change, a new generation is built next to the old one. Search uses the old one until the new one is complete, then switches in one step. Each generation has its own HNSW index.

## Searching

Vector search and PostgreSQL full-text search run together, and reciprocal rank fusion merges them. When vector search finds something above the similarity floor (`RAG_MIN_SIMILARITY`), only those passages count, because sharing a few words is weak evidence. When nothing is close enough, the answer is an empty list, not the least bad match.

The floor is 0.58 for the default model. It was set by hand from 16 test queries on the seed documents. All 8 relevant ones found the right document first (0.69 to 0.88). Of 8 unrelated ones, 7 stayed below the floor (0.43 to 0.56) and "quarterly marketing budget" reached 0.63. That is a small sample, chosen and measured on the same documents, so check the floor again with your own. Other models need another value.

## Citations

Search results carry file, version, heading and page. Evidence stores the passage id, so the interface can open the exact passage. Agents cannot cite a passage that no search returned.

When an investigation with a real model resolves an incident, a short summary of cause and fix is indexed as an incident report. Runs with the mock are not indexed, so invented text cannot become a source.

## The hashing backend

`EMBEDDING_BACKEND=hashing` needs no download. It matches shared words and does not understand meaning. The knowledge page says so when it is on.
