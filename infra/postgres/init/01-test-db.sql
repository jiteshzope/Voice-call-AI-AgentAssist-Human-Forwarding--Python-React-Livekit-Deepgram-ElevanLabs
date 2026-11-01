-- Separate databases for automated tests and e2e runs so they never touch development data.
CREATE DATABASE voiceai_test OWNER voiceai;
CREATE DATABASE voiceai_e2e OWNER voiceai;
