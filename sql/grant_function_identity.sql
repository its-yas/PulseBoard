-- Gives the Function App's managed identity access to PulseBoardDB.
-- The server uses Microsoft Entra-only authentication, so there is no SQL password:
-- the function signs in as its user-assigned managed identity.


IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'pulseboard-func-yh-uami')
    CREATE USER [pulseboard-func-yh-uami] FROM EXTERNAL PROVIDER;

-- Least privilege: read and write table data only (no schema changes).
ALTER ROLE db_datareader ADD MEMBER [pulseboard-func-yh-uami];
ALTER ROLE db_datawriter ADD MEMBER [pulseboard-func-yh-uami];

-- Check: should show the identity with both roles
SELECT p.name AS principal, r.name AS role
FROM sys.database_role_members m
JOIN sys.database_principals p ON p.principal_id = m.member_principal_id
JOIN sys.database_principals r ON r.principal_id = m.role_principal_id
WHERE p.name = 'pulseboard-func-yh-uami';

