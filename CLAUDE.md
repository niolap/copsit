# Project

Oracle DBA users download a client in their local environment (must be local for security reason). The client offer a prompt to the user. The user input request that goes in the copsit backend. The copsit backend get the client data and provide everything to Anthropic Claude API (the LLM). The LLM can request to the backend the execution of SQL statements. The client receive the output from the backend (SQL statements execution order with the statements OR output from LLM). For SQL statements execution request, the client which is connected to the Oracle database, execute the request and send them back to the LLM (along with the client session history). 

# File structure

- CLI: ./
- Backend: ./backend

# External Libraries

## Client

oracledb: Oracle DB driver for SQL execution (~8 hours integration).
Argparse (Python standard library): for arg processing
Prompt Toolkit: Interactive CLI prompt with auto-completion/history (~4 hours setup).
PyInstaller: Bundle client into self-contained executable (~8 hours setup).

# Rules

- NEVER CODE LEGACY or FALLBACK MODES unless indicated by the user explicitly. Change completly the code.
