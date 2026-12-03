-- Least-privilege access for the Function App's managed identity (the variant applied to PulseBoardDB).
-- Run in the Query Editor of PulseBoardDB as the Entra admin. Already applied on 2026-12-01: do not re-run needlessly.
-- PulseBoard's code only uses SELECT and INSERT (no UPDATE, DELETE, EXECUTE or DDL).

IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'pulseboard-func-yh-uami')
    CREATE USER [pulseboard-func-yh-uami] FROM EXTERNAL PROVIDER;

GRANT SELECT, INSERT ON SCHEMA::dbo TO [pulseboard-func-yh-uami];

-- Check: expected CONNECT (DATABASE), INSERT (SCHEMA), SELECT (SCHEMA)
SELECT pr.name, pe.permission_name, pe.class_desc
FROM sys.database_permissions pe
JOIN sys.database_principals pr ON pr.principal_id = pe.grantee_principal_id
WHERE pr.name = 'pulseboard-func-yh-uami';
