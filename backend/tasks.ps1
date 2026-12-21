<#
.SYNOPSIS
    Developer tasks for the KB Chatbot backend (Windows Makefile equivalent).
.EXAMPLE
    .\tasks.ps1 install
    .\tasks.ps1 test
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet("install", "install-ml", "install-data", "lint", "format", "typecheck", "test", "test-slow", "migrate", "openapi", "run", "check")]
    [string]$Task = "check"
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$Venv = Join-Path $PSScriptRoot ".venv"
$Python = Join-Path $Venv "Scripts\python.exe"

function Assert-Venv {
    if (-not (Test-Path $Python)) {
        throw "Virtual environment not found. Run: .\tasks.ps1 install"
    }
}

function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

switch ($Task) {
    "install" {
        if (-not (Test-Path $Python)) { Invoke-Checked "py" @("-3.11", "-m", "venv", $Venv) }
        Invoke-Checked $Python @("-m", "pip", "install", "--upgrade", "pip")
        Invoke-Checked $Python @("-m", "pip", "install", "-e", ".[dev]")
    }
    "install-ml" {
        Assert-Venv
        Invoke-Checked $Python @("-m", "pip", "install", "-e", ".[dev,ml]")
    }
    "install-data" {
        Assert-Venv
        Invoke-Checked $Python @("-m", "pip", "install", "-e", ".[dev,data]")
    }
    "lint" {
        Assert-Venv
        Invoke-Checked $Python @("-m", "ruff", "check", "src", "tests", "scripts")
        Invoke-Checked $Python @("-m", "ruff", "format", "--check", "src", "tests", "scripts")
    }
    "format" {
        Assert-Venv
        Invoke-Checked $Python @("-m", "ruff", "check", "--fix", "src", "tests", "scripts")
        Invoke-Checked $Python @("-m", "ruff", "format", "src", "tests", "scripts")
    }
    "typecheck" {
        Assert-Venv
        Invoke-Checked $Python @("-m", "mypy", "src")
    }
    "test" {
        Assert-Venv
        Invoke-Checked $Python @("-m", "pytest", "--cov=kbbot", "--cov-report=term-missing")
    }
    "test-slow" {
        Assert-Venv
        Invoke-Checked $Python @("-m", "pytest", "-m", "slow")
    }
    "migrate" {
        Assert-Venv
        Invoke-Checked $Python @("-m", "alembic", "upgrade", "head")
    }
    "openapi" {
        Assert-Venv
        Invoke-Checked $Python @("scripts\export_openapi.py")
    }
    "run" {
        Assert-Venv
        Invoke-Checked $Python @("-m", "uvicorn", "kbbot.main:create_app", "--factory", "--reload", "--host", "127.0.0.1", "--port", "8000")
    }
    "check" {
        # Stop at the first failing gate: child scripts report failure only via $LASTEXITCODE.
        foreach ($Step in @("lint", "typecheck", "test")) {
            & $PSCommandPath $Step
            if ($LASTEXITCODE -ne 0) {
                Write-Host "check failed at: $Step" -ForegroundColor Red
                exit $LASTEXITCODE
            }
        }
    }
}
