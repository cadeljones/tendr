from sqlalchemy import Column, ForeignKey, Table

from tendr.schema import metadata

office_patients = Table(
    "office_patients",
    metadata,
    Column("office_id", ForeignKey("offices.id"), primary_key=True),
    Column("patient_id", ForeignKey("patients.id"), primary_key=True),
)
