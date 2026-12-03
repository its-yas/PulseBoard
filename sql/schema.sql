-- PulseBoard schema for Azure SQL Database (PulseBoardDB)
-- Run once in the Azure portal Query Editor, signed in with your Entra account.
-- Safe to re-run: each object is only created if it does not exist.
-- Written as a single batch (no GO) so it works in the portal Query Editor.

IF OBJECT_ID('dbo.Datasets', 'U') IS NULL
CREATE TABLE dbo.Datasets (
    DatasetId     INT IDENTITY(1,1) PRIMARY KEY,
    FileName      NVARCHAR(100) NOT NULL,
    BlobPath      NVARCHAR(300) NOT NULL,   -- where the raw CSV is stored in Blob Storage
    UploadedAt    DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME(),
    RowsRead      INT NOT NULL,
    RowsValid     INT NOT NULL,
    RowsRejected  INT NOT NULL
);

IF OBJECT_ID('dbo.KpiSummary', 'U') IS NULL
CREATE TABLE dbo.KpiSummary (
    DatasetId      INT PRIMARY KEY REFERENCES dbo.Datasets(DatasetId),
    TotalRevenue   DECIMAL(18,2) NOT NULL,
    TotalOrders    INT NOT NULL,
    TotalUnits     INT NOT NULL,
    AvgOrderValue  DECIMAL(18,2) NOT NULL,
    PeriodStart    DATE NOT NULL,
    PeriodEnd      DATE NOT NULL
);

-- One row per (dataset, dimension, label), e.g. ('category', 'Office', 1234.50, 12)
IF OBJECT_ID('dbo.KpiBreakdown', 'U') IS NULL
CREATE TABLE dbo.KpiBreakdown (
    DatasetId  INT NOT NULL REFERENCES dbo.Datasets(DatasetId),
    Dimension  VARCHAR(20)   NOT NULL CHECK (Dimension IN ('category', 'region', 'month', 'product')),
    Label      NVARCHAR(100) NOT NULL,
    Revenue    DECIMAL(18,2) NOT NULL,
    Units      INT NOT NULL,
    CONSTRAINT PK_KpiBreakdown PRIMARY KEY (DatasetId, Dimension, Label)
);

-- Check: should list the three tables
SELECT name FROM sys.tables ORDER BY name;
