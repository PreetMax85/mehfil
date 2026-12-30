-- 001_extensions.sql
-- Enable core PostgreSQL 17 extensions for Mehfil:
--   pgcrypto : cryptographic helpers & UUID generation compatibility
--   pg_trgm  : trigram GIN indexes & word_similarity (<% / %>) for Hinglish fuzzy search
--   vector   : pgvector 768-dim multimodal embeddings & HNSW cosine indexing

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;
