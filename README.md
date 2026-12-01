# Copsit

AI-powered Oracle DBA assistant. Describe a problem in plain language; Copsit investigates your database, finds the root cause and proposes a fix with its impact and rollback.

## How it works

1. A small client runs **locally** next to your Oracle database (credentials and data access never leave your environment).
2. You type a request at an interactive prompt, or pass it with `--request` for unattended runs (e.g. from cron).
3. The client sends your request to the Copsit backend, which drives an LLM (Anthropic Claude).
4. The LLM asks the backend for SQL statements to run; the client executes them on your database and returns the results.
5. The LLM answers with a diagnosis, a recommended fix, a rollback procedure and suggested next investigation steps.

## Examples

### Proactive monitoring (cron)

```bash
$ crontab -e

# Daily tablespace check at 8am
0 8 * * * /usr/local/bin/copsit connect --host db-prod-01 \
  --port 1521 --service cdb1 --user copsit --password $ORACLE_PWD \
  --request "check all tablespace usage and report any above 85%" >> /var/log/copsit/tablespaces.log

# Weekly performance report, Mondays at 6am
0 6 * * 1 /usr/local/bin/copsit connect --host db-prod-01 \
  --port 1521 --service cdb1 --user copsit --password $ORACLE_PWD \
  --request "analyze top 10 slowest queries and write a weekly summary" >> /var/log/copsit/weekly.log

# Blocking sessions, every 30 minutes during business hours
*/30 9-17 * * 1-5 /usr/local/bin/copsit connect --host db-prod-01 \
  --port 1521 --service cdb1 --user copsit --password $ORACLE_PWD \
  --request "check for blocking sessions over 5 minutes" >> /var/log/copsit/locks.log
```

### On-call emergency

```text
copsit> Getting ORA-01555 snapshot too old errors in the payments job

AI ANALYSIS
Root Cause Identified:
 - UNDO tablespace retention too low for long-running query
 - Affected query: PAYMENT_BATCH_PROC (running 4hrs)

Current Configuration:
 - undo_retention = 3600 (1 hour)
 - PAYMENT_BATCH_PROC requires 4+ hours to complete
 - UNDO space available: 15GB (sufficient)

Recommended Fix:
ALTER SYSTEM SET undo_retention = 10800 SCOPE=BOTH;

App Impact:
 - No application restart required
 - Takes effect immediately for new transactions
 - Zero downtime

Rollback Procedure:
ALTER SYSTEM SET undo_retention = 3600 SCOPE=BOTH;

Next Steps (for investigation):
[A] Examine PAYMENT_BATCH_PROC execution plan
[B] Review historical UNDO usage patterns
[C] Check if other queries might be affected
```

### Diagnose an issue

```text
copsit> Database suddenly slow after deployment

AI ANALYSIS
Checked: execution plans, wait events, resource contention
Found: 347 full table scans on ORDERS table (10x increase)

Root Cause:
Missing index after schema change in v2.4.1

Evidence:
 - Query plan changed: INDEX RANGE SCAN -> FULL TABLE SCAN
 - Average query time: 45ms -> 2.3s (51x slower)
 - Affects 85% of user-facing queries

Recommended Fix:
CREATE INDEX idx_orders_status ON orders(status, created_date);

App Impact:
 - Index creation: ~2 minutes on 500K rows
 - ONLINE build supported (no table locks)
 - Zero downtime

Rollback Procedure:
DROP INDEX idx_orders_status;

Next Steps (for investigation):
[A] Review deployment diff for other dropped indexes
[B] Analyze full table scan patterns before/after
[C] Examine other tables affected by deployment
```

## Development

### Client (DBA Tool)

Connect to Oracle database with AI assistance:

```bash
# Install client dependencies
source venv/bin/activate
pip install -r requirements-client.txt

# Connect to Oracle
source venv/bin/activate
export COPSIT_BACKEND_URL=http://localhost:8000
python copsit.py connect --host localhost --port 1521 --service db1 --user copsit
```

### Backend

```bash
cd backend
source venv/bin/activate

# Run in production mode (default)
python main.py

# Run in clean debug mode (recommended for development)
export ENVIRONMENT_MODE=DEV
python main.py

# Run in verbose debug mode (includes third-party SDK logs)
export ENVIRONMENT_MODE=DEV
export DEBUG_VERBOSE=true
python main.py
```

## Self-hosting the backend

The client talks to `https://app.copsit.com` by default. To run your own backend, you need an Anthropic API key.

```bash
cd backend
cp .env.example .env   # set ANTHROPIC_API_KEY
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python main.py
```

Production deployment uses Docker Swarm with the provided `docker-compose.yml`, `nginx.conf` (replace `app.example.com` with your domain) and `certbot.sh` for certificate renewal:

```bash
export COPSIT_DOMAIN=app.example.com COPSIT_WEBROOT=/path/to/nginx/html
docker swarm init
./deploy-backend.sh      # builds the image and deploys the stack
```

Defaults: 100 requests/hour per IP (API), 10 requests/minute (downloads), `/health` health check.

## Client Build

Create self-contained executable for distribution:

### Distribution

```bash
# Copy executable to target system
scp ./dist/copsit user@target:/usr/local/bin/

# Set backend URL (optional - defaults to http://localhost:8000)
export COPSIT_BACKEND_URL=https://your-backend.example.com

# Use directly - no installation needed
./copsit connect --host localhost --port 1521 --service xe --user scott
```

## Environment Variables

### Client (CLI)
- **`COPSIT_BACKEND_URL`**: Backend API URL (default: `https://app.copsit.com`, the hosted backend)
  ```bash
  # Use production backend (default)
  copsit connect --host localhost --port 1521 --service xe --user scott
  
  # Use local backend for development
  COPSIT_BACKEND_URL=http://localhost:8000 copsit connect --host localhost --port 1521 --service xe --user scott
  
  # Use custom backend  
  COPSIT_BACKEND_URL=http://192.168.1.100:8000 copsit connect --host localhost --port 1521 --service xe --user scott
  ```

### Backend
- **`ENVIRONMENT_MODE`**: Controls logging and debug features (default: `PROD`)
  - `PROD`: Production mode with INFO level logging
  - `DEV`: Debug mode with DEBUG level logging, detailed request/response logs
- **`DEBUG_VERBOSE`**: Controls third-party library debug logging (default: `false`)
  - `false`: Clean debug output, suppresses AWS/Anthropic SDK logs
  - `true`: Verbose debug output, includes all third-party library logs
- **`ANTHROPIC_API_KEY`**: Required for LLM functionality

## Architecture

- **`copsit-learning.py`**: PDF processing tool with ML dependencies (dev/build time only)
- **`copsit`**: Lightweight DBA client with pre-built embeddings (production)
- **`build_client.py`**: Creates self-contained executable without ML libraries

This separation eliminates heavy ML dependencies from the final executable while maintaining full RAG functionality.

## Compatible Builds

### Windows

Use the last RU from python 3.8:

```bash
# Create git tag for versioning (optional)
git tag v1.0.0

# Setup environment
python -m venv venv
.\venv\Scripts\activate.bat
pip install -r requirements-client.txt

# Download Oracle Instant Client to ./oracle-instant-client/
# See https://www.oracle.com/database/technologies/instant-client/winx64-64-downloads.html

# Build with automatic version detection
python build-win10.py --output-dir ./dist --backend-url https://app.example.com

# Check version
.\dist\copsit.exe --version

# Test build
.\dist\copsit.exe connect --host localhost --port 1521 --service xe --user scott
```

#### Windows Version Management

Similar to Linux builds, Windows build automatically detects version from git:

```bash
# With git tag
git tag v1.0.0
python build-win10.py --output-dir ./dist
# Creates: copsit.exe with version "v1.0.0"

# Without tag (uses commit hash)
python build-win10.py --output-dir ./dist
# Creates: copsit.exe with version "dev-abc1234"

# Manual version override
python build-win10.py --output-dir ./dist --version "v1.2.0-beta"
```

### Rocky Linux 8 Build (Recommended)

For good compatibility with modern systems (GLIBC 2.28+) and newer OpenSSL:

```bash
# Create a git tag for versioning (optional)
git tag v1.0.0

# Build executable compatible with RHEL 8/Rocky 8 and newer systems
./build-rocky8.sh

# The executable will be available at:
./dist-rocky8/copsit

# Check version
./dist-rocky8/copsit --version

# Test the build
./dist-rocky8/copsit connect --host localhost --port 1521 --service cdb1 --user system
```

#### Version Management

The build system automatically extracts version information from git:

- **With git tags**: `git tag v1.0.0` → Version: `v1.0.0`
- **Without tags**: Uses commit hash → Version: `dev-abc1234`
- **No git**: Falls back to → Version: `dev-unknown`

```bash
# Create and push version tags
git tag v1.0.0
git push origin v1.0.0

# Build with version
./build-rocky8.sh
# Output: Version: v1.0.0

# Version appears in:
./dist-rocky8/copsit --version    # CLI version command
./dist-rocky8/copsit connect ...  # Banner display
```

**Note**: The Rocky Linux 8 build is recommended as it provides better compatibility with modern Python packages while still supporting systems from 2019+.

## License

Licensed under the [Apache License 2.0](LICENSE).
