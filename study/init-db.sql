-- Only the database container receives the bootstrap superuser password.
\getenv app_password STUDY_DB_PASSWORD
CREATE ROLE study_app LOGIN PASSWORD :'app_password';
GRANT CONNECT ON DATABASE annotation TO study_app;
GRANT USAGE, CREATE ON SCHEMA public TO study_app;
