-- HR schema. Trap markers refer to ARCHITECTURE.md section 7.
DROP SCHEMA IF EXISTS hr CASCADE;
CREATE SCHEMA hr;

CREATE TABLE hr.departments (
  id          SERIAL PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,      -- 'Engineering', not 'engineering'  <- trap 1
  cost_center TEXT NOT NULL
);

CREATE TABLE hr.employees (
  id         SERIAL PRIMARY KEY,
  full_name  TEXT NOT NULL,
  email      TEXT UNIQUE,
  dept_id    INT REFERENCES hr.departments(id),
  manager_id INT REFERENCES hr.employees(id),   -- self-ref      <- trap 2
  hired_on   DATE NOT NULL,
  status     CHAR(1) NOT NULL DEFAULT 'A'       -- A/T/L         <- trap 3
    CHECK (status IN ('A','T','L'))
);

CREATE TABLE hr.salaries (
  id           SERIAL PRIMARY KEY,
  employee_id  INT NOT NULL REFERENCES hr.employees(id),
  amount_cents BIGINT NOT NULL,                 -- cents!        <- trap 4
  currency     CHAR(3) NOT NULL DEFAULT 'USD',
  start_date   DATE NOT NULL,
  end_date     DATE                             -- NULL=current  <- trap 5
);

CREATE TABLE hr.attendance (
  id          BIGSERIAL PRIMARY KEY,
  employee_id INT NOT NULL REFERENCES hr.employees(id),
  work_date   DATE NOT NULL,
  hours       NUMERIC(4,2) NOT NULL,
  entry_type  TEXT NOT NULL                     -- WORK/PTO/SICK <- trap 6
    CHECK (entry_type IN ('WORK','PTO','SICK','HOLIDAY'))
);

CREATE TABLE hr.projects (
  id           SERIAL PRIMARY KEY,
  name         TEXT NOT NULL,
  dept_id      INT REFERENCES hr.departments(id),
  budget_cents BIGINT NOT NULL,
  started_on   DATE NOT NULL,
  ended_on     DATE
);

CREATE TABLE hr.project_members (
  project_id     INT REFERENCES hr.projects(id),
  employee_id    INT REFERENCES hr.employees(id),
  role           TEXT NOT NULL,
  allocation_pct INT NOT NULL,
  PRIMARY KEY (project_id, employee_id)         -- fan-out       <- trap 7
);

CREATE INDEX ON hr.employees (dept_id);
CREATE INDEX ON hr.salaries (employee_id) WHERE end_date IS NULL;
CREATE INDEX ON hr.attendance (employee_id, work_date);

-- Table comments are navigational only. Trap semantics (cents, effective
-- dating, status codes) live in src/sqlagent/semantics/model.yaml by design.
COMMENT ON TABLE  hr.departments      IS 'Company departments and their cost centers';
COMMENT ON TABLE  hr.employees        IS 'People, their department, manager and employment status';
COMMENT ON TABLE  hr.salaries         IS 'Effective-dated salary history, one row per salary period';
COMMENT ON TABLE  hr.attendance       IS 'Daily attendance entries: worked hours, PTO, sick leave';
COMMENT ON TABLE  hr.projects         IS 'Projects owned by departments, with budgets';
COMMENT ON TABLE  hr.project_members  IS 'Which employees are allocated to which projects';
