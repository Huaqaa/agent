# AI Agent System

> A multi-modal AI agent system integrating database querying, ERP connectivity, and intelligent data analysis capabilities.

---

## 📸 System Preview

### Frontend Interface
![Frontend Interface](./mdpng/frontend.png)
*AI Agent interface, supporting natural language interaction*

---

## 🎯 What is this?

This is an enterprise-grade AI agent system that allows users to interact with databases, analyze data, and process documents using natural language. Built upon vLLM and Qwen models, it provides intelligent automation solutions for business processes.

**Core Capabilities:**
- Convert natural language to SQL queries
- Automated analysis of Excel/CSV data and provide insights
- Generate visualized charts and reports
- Process employee timesheets and generate visual summaries
- Multi-language translation (Chinese/English/Khmer)

---

## ✨ System Highlights

- 🤖 **5 AI-Driven Operation Modes**
  - Knowledge Base Q&A
  - Natural Language Database Query
  - Automated Data Analysis
  - ERP System Integration
  - Multi-language Translation

- 💾 **Intelligent Database Integration**
  - Generate SQL from natural language
  - Schema-based query validation
  - Support cross-database queries
  - Security checks (Read-only mode by default)

- 📊 **Intelligent Data Analysis**
  - Statistical analysis and regression models
  - Outlier detection and trend analysis
  - Automated chart generation
  - Support for Excel, CSV, and PDF files

- 🌐 **Multi-language Support**
  - Traditional Chinese ⇄ English
  - Chinese ⇄ Khmer
  - Custom glossary integration

- 📋 **Excel Processing Tool**
  - Automated timesheet aggregation and chart generation
  - Embed bar charts in Excel
  - Category breakdown and percentage statistics
  - Professional formatted output

---

## 🏗️ System Architecture

```
┌─────────────┐
│    User     │
└──────┬──────┘
       │
       ▼
┌───────────────────────────────┐
│  Streamlit Frontend Interface │
│  - Multi-mode UI              │
│  - File Upload                │
│  - Chart Display              │
└──────────┬────────────────────┘
           │
           ▼
┌───────────────────────────────┐
│  Flask Backend API            │
│  - Request Routing            │
│  - Session Management         │
│  - Stream Processing          │
└──────────┬────────────────────┘
           │
           ▼
┌───────────────────────────────┐
│  vLLM Inference Engine        │
│  - Qwen 30B (Inference)       │
│  - Qwen 4B (Translation)      │
└──────────┬────────────────────┘
           │
       ┌───┴───┬────────┬─────────┐
       ▼       ▼        ▼         ▼
   ┌──────┐ ┌────┐  ┌─────┐  ┌─────┐
   │  DB  │ │ERP │  │Files│  │ RAG │
   └──────┘ └────┘  └─────┘  └─────┘
```

---

## Environment Requirements
- Running Device: NVIDIA L40S 48G
- Python 3.10.9
- vLLM Server (Running Qwen models)
- MS SQL Server (Optional, for database query mode)

### Starting the System
The backend will run on http://localhost:5001

The frontend will open in the browser at https://localhost:8501

```bash
# Terminal 1: Start backend server
# Enter directory
cd backend

# Start backend server
gunicorn -w 1 \
--threads 8 \
--worker-class gthread \
--reload \
-b 0.0.0.0:5001 \
--timeout 180 \
--access-logfile - \
--error-logfile - \
vllm_agent:app

# Terminal 2: Start frontend (open new terminal)
cd frontend
python -m streamlit run app.py --server.sslCertFile=cert.pem --server.sslKeyFile=key.pem

```

### ⚠️ Important: Necessary Configuration

**This repository contains code only.** 

1. **Database Schema** (`schemas/`) - JSON files describing the database structure
2. **Knowledge Base** (`information/`) - Company Q&A, glossaries, syntax examples
3. **Prompt Templates** (`prompts/`) - LLM instruction files for various operation modes

---

## 📖 Feature Descriptions

### 1. 💬 General Chat & Knowledge Base Q&A

Interact with the AI assistant using natural language. The system references a custom knowledge base to answer company-related questions.

**Use Cases:**
- Company information queries
- Internal document search
- General assistance
- Translation support

**Features:**
- RAG (Retrieval-Augmented Generation)
- Context-aware responses
- Document reference support

---

### 2. 🗄️ Database Query Mode

Converts natural language questions into SQL queries and executes them securely against the database.

**Example:**
```
User: "What are the top 10 records in table_1?"

System generates and executes:
SELECT TOP 10 * from table_1
```

**Features:**
- Schema-based query generation
- Multi-database support
- SQL injection protection
- Read-only safe mode
- Natural language result explanation

**Security Mechanisms:**
- Validate queries before execution
- Block `UPDATE`, `DELETE`, `DROP` commands
- Adhere to database permissions

---

### 3. 📊 Data Analysis Mode

Upload Excel, CSV, or PDF files for intelligent analysis, automatically generating insights and visual charts.

**Analysis items include:**
- Descriptive statistics (Mean, Median, Standard Deviation)
- Missing value detection
- Outlier identification (IQR method)
- Correlation analysis
- Linear regression modeling
- Clustering analysis (K-means)

**Chart Generation:**
- Bar charts, line charts, scatter plots
- Distribution histograms
- Correlation heatmaps
- Custom visualizations based on data

**Example Workflow:**
1. Upload sales data CSV
2. Ask: "What is the trend of monthly revenue?"
3. The system analyzes data, generates charts, and provides insights.

---

### 4. 🏢 ERP Integration

Query and analyze ERP system reports through a natural language interface.

**Supported Operations:**
- Report queries
- Data extraction
- Cross-reference analysis
- Automated summarization

---

### 5. 🌐 Translation Service

Professional translation service supporting custom glossaries to handle industry-specific terminology.

**Supported Languages:**
- Traditional Chinese ⇄ English
- Chinese ⇄ Khmer
- English ⇄ Khmer

**Features:**
- Custom glossary matching
- Context-aware translation
- Batch processing support
- Terminology consistency

**Glossary System:**
- Pre-defined term mapping
- Company-specific vocabulary
- Technical terminology retention

---

## 📋 Timesheet Processing Tool

A standalone Excel processing tool that converts employee work records into professional reports with visual charts.

### Features

- **Automated Aggregation**: Calculates total hours for each employee
- **Category Breakdown**: Displays time allocation across different work categories
- **Visual Analysis**: Generates embedded bar charts for each employee
- **Professional Formatting**: Clean Excel output with proper alignment and spacing

### Input Format

An Excel file containing the following columns is required:
- `employee_id`: Employee ID
- `employee_name`: Employee Name
- `category`: Work category (e.g., "Project", "Meeting", "Bug Fixing")
- `hours`: Working hours (numeric)
- `log_date`: Work date (optional)

### Output Content

The Excel file will contain:
- Total working hours per employee
- Category breakdown and percentages
- Embedded bar charts displaying time allocation
- Professional formatting and appropriate column widths


**Via Web Interface:**
1. Select "General Chat" mode
2. Upload your timesheet Excel file
3. Click "Start Processing"
4. Download the generated summary report

### Feature Demonstration

This tool processes employee work records as follows:

| Before Processing (Input) | After Processing (Output) |
|----------------|----------------|
| Individual time records by date | Aggregated by employee with charts |
| Multiple records per employee | One total record per employee |
| No visualization | Embedded bar charts |

Reference Demo Files:
- `demo_input.xlsx` - Sample input data
- `demo_output.xlsx` - Generated summary with charts


<table>
<tr>
<td width="50%">
<img src="./mdpng/demo_input.png" alt="Input Example"/>
<p align="center"><b>Input: Employee Work Records</b></p>
</td>

<td width="50%">
<img src="./mdpng/demo_output.png" alt="Output Example"/>
<p align="center"><b>Output: Aggregated Report with Charts</b></p>
</td>
</tr>
</table>

---
### RAG Example

Add the following data beforehand in `company_info.xlsx`
| Q | A |
|----------------|----------------|
| Zhuang Jia Hua's resume | <resume content>|

<table>
<tr>
<td width="50%">
<img src="./mdpng/rag_ex1.png" alt="RAG Example"/>
<p align="center"><b>RAG Example</b></p>
</td>

<td width="50%">
<img src="./mdpng/rag_ex2.png" alt="RAG Example"/>
<p align="center"><b>RAG Example</b></p>
</td>
</tr>
</table>


## 🗂️ Project Structure

```
agent/
├── main/
    ├── backend/                      # Flask Backend Server
    │   ├── vllm_agent.py            # Main API Server & Routing
    │   ├── db_process.py            # Database Query Processing
    │   ├── erp_process.py           # ERP Integration Logic
    │   ├── general_analysis.py      # Data Analysis Module
    │   ├── report_analysis.py       # Report Processing (Abstracted)
    │   ├── generate_chart.py        # Chart Generation Engine
    │   └── translate.py             # Translation Service
    │
    ├── frontend/                     # Streamlit Web Interface
    │   ├── app.py                   # Main frontend application
    │   ├── worklog.py               # Timesheet Processing Tool
    │   ├── demo_output.xlsx         # Sample Output
    │   └── cert.pem / key.pem       # SSL Certificates
    │
    ├── information/                  # Knowledge Base (Not included in repo)
    │   ├── company_qa.xlsx          # Company Q&A Knowledge Base
    │   ├── glossary.xlsx            # Translation Glossary
    │   └── syntax_example.md        # SQL Syntax Reference
    │
    ├── prompts/                      # LLM Prompts (Not included in repo)
    │   ├── smart_sql_generator.md   # Database Query Prompt
    │   ├── general_analysis_stream.md
    │   ├── report_analysis_stream.md
    │   ├── generate_chart.md
    │   └── ...                      # (8 prompt files in total)
    │
    ├── schemas/                      # Database Schema (Not included in repo)
    │   ├── db1/schema.json
    │   ├── db2/schema.json
    │   └── db3/schema.json
    │
    ├── .env.example                  # Environment variables template
    ├── .gitignore                    # Git ignore rules
    ├── README_en.md                  # Project description (English version)
    ├── README.md                     # Project description (Chinese version)
    ├── requirements.txt              # Python dependencies
    └── demo_input.xlsx               # Sample timesheet data
```

---

## 🔒 Security Notes

- **SSL/TLS:** Use HTTPS in production (cert.pem / key.pem provided)
- **Input Validation:** All user inputs are sanitized before processing
- **SQL Injection:** Prevented via parameterized queries and validation

---

## 📝 Notes
### About this Project

This is a **portfolio project** showcasing an enterprise-grade AI agent implementation and production-level architecture. This repository demonstrates:

- Multi-modal AI agent design patterns
- LLM and business system integration
- Natural language to SQL conversion
- Automated data analysis pipelines
- Excel processing automation```

**What is not included:**
- Proprietary business logic and optimization
- Production environment database schemas
- Company-specific knowledge base
- Fine-tuned prompt engineering

### Future Enhancements

Potential improvements (not yet implemented):
- Image upload and reading
- Model fine-tuning capabilities
- Multi-action orchestration
---

## 👤 Author

**[Zhuang Jia Hua]**
- AI Engineer
- Specialties: Computer Vision, AI Agents
- Github : [asd00a477@gmail.com]
- Email: [asd00a477@gmail.com]

---