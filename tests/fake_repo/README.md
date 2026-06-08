# 📦 TaskFlow API

> A lightweight task management REST API built with Python and FastAPI.

![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)
![License](https://img.shields.io/badge/License-MIT-green.svg)
![Coverage](https://img.shields.io/badge/Coverage-78%25-yellow.svg)
![Build](https://img.shields.io/badge/Build-passing-brightgreen.svg)

## Overview

TaskFlow is an opinionated task management API designed for small teams. It supports projects, tasks, labels, and basic reporting.

## Features

- 🗂️ Project and task CRUD operations
- 🏷️ Label system with color support
- 👥 User authentication via JWT
- 📊 Basic analytics and reporting
- 🔔 Webhook notifications
- 📄 OpenAPI documentation

## Quick Start

```bash
# Clone the repo
git clone https://github.com/your-org/taskflow-api.git
cd taskflow-api

# Install dependencies
pip install -r requirements.txt

# Set up environment
cp .env.example .env

# Run migrations
python scripts/migrate.py

# Start the server
uvicorn src.api.main:app --reload
```

## Architecture

```
src/
├── api/          # Route handlers and middleware
├── models/       # SQLAlchemy ORM models
├── services/     # Business logic layer
└── utils/        # Shared utilities and helpers
```

## API Endpoints

| Method | Endpoint              | Description          |
|--------|-----------------------|----------------------|
| GET    | `/api/v1/tasks`       | List all tasks       |
| POST   | `/api/v1/tasks`       | Create a task        |
| GET    | `/api/v1/tasks/{id}`  | Get task by ID       |
| PUT    | `/api/v1/tasks/{id}`  | Update a task        |
| DELETE | `/api/v1/tasks/{id}`  | Delete a task        |
| GET    | `/api/v1/projects`    | List all projects    |
| POST   | `/api/v1/projects`    | Create a project     |
| GET    | `/api/v1/analytics`   | Get usage analytics  |

## Configuration

See [docs/configuration.md](docs/configuration.md) for full environment variable reference.

## Contributing

Please read [CONTRIBUTING.md](CONTRIBUTING.md) before submitting a PR.

## License

This project is licensed under the MIT License — see [LICENSE](LICENSE) for details.

## Known Issues

- [ ] Webhook retry logic not yet implemented (#42)
- [ ] Pagination breaks with > 10k results (#38)
- [ ] Analytics endpoint slow for large datasets (#51)
