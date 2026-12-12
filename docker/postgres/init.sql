CREATE DATABASE catalyflow_test OWNER catalyflow;
\connect catalyflow
CREATE EXTENSION IF NOT EXISTS vector;
\connect catalyflow_test
CREATE EXTENSION IF NOT EXISTS vector;
