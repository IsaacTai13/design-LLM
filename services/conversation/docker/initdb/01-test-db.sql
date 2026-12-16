-- Runs only the first time the PostgreSQL container starts.
-- The tests use their own database so they never wipe your real chats.
CREATE DATABASE conversations_test;
