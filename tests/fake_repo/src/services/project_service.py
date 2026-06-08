"""
Project service — business logic layer.
"""

from sqlalchemy.orm import Session
from typing import Optional, List

from src.models.project import Project, ProjectCreate


class ProjectService:
    def __init__(self, db: Session):
        self.db = db

    def get_projects(self, user_id: int, skip: int = 0, limit: int = 20) -> List[Project]:
        return (
            self.db.query(Project)
            .filter(Project.owner_id == user_id)
            .offset(skip)
            .limit(limit)
            .all()
        )

    def get_project(self, project_id: int) -> Optional[Project]:
        return self.db.query(Project).filter(Project.id == project_id).first()

    def create_project(self, data: ProjectCreate, owner_id: int) -> Project:
        project = Project(
            name=data.name,
            description=data.description,
            owner_id=owner_id,
        )
        self.db.add(project)
        self.db.commit()
        self.db.refresh(project)
        return project
