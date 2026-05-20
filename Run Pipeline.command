#!/bin/bash

# Go to the project folder
cd ~/ai-relationship-graph

echo "======================================"
echo "  AI Relationship Graph - Pipeline"
echo "======================================"
echo ""

# Start PostgreSQL if not running
brew services start postgresql@15 2>/dev/null
sleep 2

# Run the pipeline (NVDA + MSFT by default)
.venv/bin/python scripts/run_pipeline.py

echo ""
echo "======================================"
echo "  Opening Dashboard..."
echo "======================================"
echo ""

# Open browser
sleep 1
open http://localhost:8501

# Launch dashboard
.venv/bin/streamlit run src/dashboard/app.py
