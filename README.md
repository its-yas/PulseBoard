===============================================================================
 PULSEBOARD  -Cloud BI Pipeline-
 UIR - Cloud Computing & Virtualization - Prof. Ouassim Karrakchou & Awatif ROUIJEL
 Student: Yasmine HALFI (solo)            
===============================================================================


## What it does
A manager uploads a sales CSV on a web dashboard. An Azure Function then:
1. archives the raw file in Blob Storage;
2. validates and cleans the rows, counting rejected rows by reason;
3. computes revenue, orders, units, average order value, and breakdowns by category, region, month and top products;
4. stores the results in Azure SQL Database.

The dashboard re-reads the results from SQL. Application Insights records every request and the pipeline's log lines.


## Live URLs
- Dashboard: https://pulseboard-func-yh-d3bgb3bfe8hre9cv.switzerlandnorth-01.azurewebsites.net/api/dashboard
- Health: https://pulseboard-func-yh-d3bgb3bfe8hre9cv.switzerlandnorth-01.azurewebsites.net/api/health


## 4 Services 
- Azure Functions (Flex Consumption, Python 3.14)
- Blob Storage
- Azure SQL Database (serverless free offer, Entra-only)
- Application Insights


-------------------------------------------------------------------------------
COMMAND REFERENCE
-------------------------------------------------------------------------------
 
 ```powershell
 cd C:\Dev\pulseboard\backend
 .\.venv\Scripts\Activate.ps1
 pip install -r requirements.txt
 python -m unittest discover -s tests -v      
 func start
 func azure functionapp publish pulseboard-func-yh
```

 Local URLs:  http://localhost:7071/api/health
              http://localhost:7071/api/dashboard
              http://localhost:7071/api/kpis
 Azure URLs (after deploy):
   https://pulseboard-func-yh-d3bgb3bfe8hre9cv.switzerlandnorth-01.azurewebsites.net/api/dashboard
   .../api/health   (upload needs the "default" function key)



## Architecture

```
Browser ── GET /api/dashboard ──────────────► dashboard page (HTML served by the Function App)
   │
   └── POST /api/upload?code=<function key> ─► Azure Functions (pulseboard-func-yh, Flex Consumption, Python)
                                                 1. save raw CSV ──────────► Azure Blob Storage  (stpulseboarddata / datasets/raw/)
                                                 2. clean + compute KPIs (Python)
                                                 3. save KPIs ─────────────► Azure SQL Database  (PulseBoardDB)
                                                 4. save latest.json copy ─► Blob (datasets/results/, fallback)
   GET /api/kpis ─► reads Azure SQL (falls back to latest.json if SQL is unreachable)
   All function logs ─► Application Insights (pulseboard-func-yh)
```

| Azure service        | Role in PulseBoard                                                        |
|----------------------|---------------------------------------------------------------------------|
| Blob Storage         | Container`datasets`:raw uploaded CSV , a JSON copy of the last result     |
| Azure Functions      | Serverless HTTP API: upload/processing, KPI read, dashboard , health check|
| Azure SQL Database   | Structured KPI storage (tables `Datasets`, `KpiSummary`, `KpiBreakdown`)  |
| Application Insights | Monitoring: requests, logs, failures of the functions                     |

Security choices: container is private; upload requires the function key (`authLevel: function`);
Function App reaches Blob and SQL with its managed identity (no keys/passwords in code/settings);SQL server is Microsoft Entra-only.
