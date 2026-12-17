# BQ Lab

BQ Lab is a desktop app for browsing and querying Google BigQuery. It follows the same kind of layout as Oracle SQL Developer: a connection tree, a SQL worksheet, a result grid, and a schema view.

The app is built with PyQt6. Queries use a Google service-account JSON key that stays on your computer. BQ Lab saves the connection (name, project, location, and the path to that file) so you do not pick the key again next time.

## Features

- Save more than one connection. Each one points at a key file on disk and a job project.
- Browse datasets, tables, views, materialized views, external tables, and snapshots.
- Inspect columns, nested fields, partitioning, clustering, and view SQL.
- Run the current statement, the selection, or the whole worksheet.
- Download a limited number of rows. The default is **2,000**, and you can change it.
- Sort and copy the rows that were downloaded.
- Export those rows to CSV, Excel (`.xlsx`), JSON, tab-delimited text, pipe-delimited text, or Parquet.
- Open a workspace folder, save `.sql` files into it, and see the Git branch and remote.
- Use a terminal in the window (Command Prompt, PowerShell, or a Linux shell) to `git add`, `git commit`, and `git push`.
- Keep worksheets and query history between sessions.

## Requirements

- Python 3.10 or newer
- A Google Cloud service account key (JSON) with permission to list datasets and run queries

These project roles are enough for browsing and querying:

- BigQuery Job User (`roles/bigquery.jobUser`)
- BigQuery Data Viewer (`roles/bigquery.dataViewer`)
- BigQuery Metadata Viewer (`roles/bigquery.metadataViewer`)

Create the key in Google Cloud Console: IAM & Admin → Service Accounts → select the account → Keys → Add key → JSON. Store the file somewhere outside this repository.

## Run

From this folder:

| System | Command |
| --- | --- |
| Windows | Double-click `run.bat`, or run it from a terminal |
| PowerShell | `.\run.ps1` |
| macOS or Linux | `chmod +x run.sh && ./run.sh` |

The script creates `.venv`, installs the packages in `requirements.txt`, and starts the app. On Windows the console closes after a short check and the window stays open. If startup fails, run this in the project folder to see the error:

```text
.venv\Scripts\python.exe -m bqlab
```

If PowerShell blocks `run.ps1`, use `run.bat` or:

```text
powershell -ExecutionPolicy Bypass -File .\run.ps1
```

## Use the app

1. Choose **File → New Connection**.
2. Pick the service-account JSON file. The project id is filled in from the key when the file contains one. You can change it if queries should run in a different project that the account can access.
3. Set **Location** to the region of the tables you query (`US`, `EU`, `us-central1`, and so on). Leave **Default** only for datasets in the US multi-region.
4. Save. BQ Lab connects and lists datasets.
5. Expand a dataset, then a table or view. Double-click an object to open its schema. Right-click a table and choose **Query first rows** to draft a `SELECT`.
6. Press **Ctrl+Enter** to run the statement at the cursor (or the highlighted text). Press **F5** to send the whole worksheet as one BigQuery script. Statements use standard SQL. A script shows the last result set.

The fetch limit is the spin box in the toolbar and also **File → Preferences**. It is stored with the rest of your settings. Raising it downloads more rows into the grid. It does not rewrite your SQL, and it does not reliably reduce the bytes BigQuery bills. Add filters, especially partition filters, in the statement itself when you query large tables.

`SELECT` results can be sorted by clicking a column header and copied with Ctrl+C. Nested `STRUCT` fields appear under the parent field in the browser and in the schema tab.

**Export** writes the rows currently in the grid, in the current sort order. Use **Export…** on the Results tab, or **Ctrl+E**. Formats:

| Format | File |
| --- | --- |
| CSV | `.csv` |
| Excel workbook | `.xlsx` |
| JSON | `.json` (one object per row) |
| Tab-delimited text | `.txt` |
| Pipe-delimited text | `.txt` |
| Parquet | `.parquet` |

Empty cells are null. `NUMERIC` and `BIGNUMERIC` values are written as text in Excel, JSON, and Parquet so the full precision is kept.

## Workspace and Git

**File → Open Workspace…** (Ctrl+Shift+O) chooses a folder on disk. BQ Lab remembers that folder. The Workspace tab lists its files and reads the Git branch, remote URL, and whether anything is uncommitted. That read does not change the repository.

**Workspace → New SQL File in Workspace…** creates a `.sql` file in the folder (or in the directory selected in the tree) and opens it. **Ctrl+S** saves the worksheet. When a workspace is open, Save starts in that folder. Closing the workspace does not delete files.

If the folder is not a Git repository yet, or it has no remote, the banner says so. Create the repository and point it at the remote from the terminal, for example:

```text
git init
git remote add origin https://github.com/you/sql-workspace.git
git add .
git commit -m "Add queries"
git push -u origin HEAD
```

Git must be installed and on `PATH`. The key file for BigQuery should stay outside the workspace so it is not committed. `.gitignore` in this project already ignores common key names.

## Terminal

The **Terminal** tab at the bottom is an interactive shell, in the same role as the terminal in Visual Studio Code. New shells start in the workspace folder.

| System | Shells |
| --- | --- |
| Windows | Command Prompt, PowerShell, Linux (WSL) when `wsl.exe` is installed, and Git Bash when it is installed |
| Linux | The login shell, plus bash or zsh when they are installed |
| macOS | The login shell, plus bash or zsh when they are installed |

**Ctrl+`** opens a terminal. The Shell list chooses what the next terminal starts. Type commands the same way you would in a standalone window, including `git add`, `git commit -m "message"`, and `git push`. `git commit` with no message opens an editor inside the shell; `git commit -m` stays in one line.

Ctrl+C copies the selection. With no selection it interrupts the program. Ctrl+V pastes. The pager is set to `cat` so `git log` and `git diff` print straight into the panel.

Connections, open worksheets, the fetch limit, and query history are saved on this computer:

| System | Configuration file |
| --- | --- |
| Windows | `%APPDATA%\BQLab\config.json` |
| macOS | `~/Library/Application Support/BQLab/config.json` |
| Linux | `~/.config/bqlab/config.json` |

Set `BQLAB_CONFIG_DIR` if you want that file somewhere else. The key file is not copied into the configuration. Only its path is stored. Logs are written under a `logs` folder next to the configuration file.

## Troubleshooting

**Dataset is in location …**  
Edit the connection and set Location to that region, then connect again.

**Access denied**  
Grant the service account Job User, Data Viewer, and Metadata Viewer on the job project. Dataset-level access alone is not enough to list every dataset in the project.

**The window never opens**  
Run `.venv\Scripts\python.exe -m bqlab` (or `.venv/bin/python -m bqlab`) and read the traceback. Also check the log file named above.

## License

The BQ Lab source code is licensed under the MIT License. See [LICENSE](LICENSE).

PyQt6 is published by Riverbank Computing under the GNU GPL v3, unless you have a commercial Qt license. `google-cloud-bigquery` and `pyarrow` are licensed under the Apache License 2.0. `openpyxl` and `pywinpty` are licensed under the MIT License. `pywinpty` is used on Windows for the terminal.
