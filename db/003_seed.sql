-- Deterministic seed so eval results are reproducible.
TRUNCATE hr.project_members, hr.projects, hr.attendance, hr.salaries, hr.employees, hr.departments RESTART IDENTITY CASCADE;
SELECT setseed(0.42);

INSERT INTO hr.departments (name, cost_center) VALUES
  ('Engineering','CC-100'), ('Sales','CC-200'), ('Marketing','CC-300'),
  ('Finance','CC-400'),     ('People Operations','CC-500');

-- 60 employees. Status mix: ~78% active, ~15% terminated, ~7% on leave.
WITH names(full_name) AS (VALUES
  ('Ada Lovelace'),('Grace Hopper'),('Alan Turing'),('Katherine Johnson'),('Linus Torvalds'),
  ('Barbara Liskov'),('Donald Knuth'),('Margaret Hamilton'),('Ken Thompson'),('Radia Perlman'),
  ('Dennis Ritchie'),('Frances Allen'),('Edsger Dijkstra'),('Jean Bartik'),('Tim Berners-Lee'),
  ('Shafi Goldwasser'),('Vint Cerf'),('Anita Borg'),('Bjarne Stroustrup'),('Carol Shaw'),
  ('James Gosling'),('Sophie Wilson'),('Guido van Rossum'),('Adele Goldberg'),('Rich Hickey'),
  ('Lynn Conway'),('Rob Pike'),('Evelyn Boyd Granville'),('Brian Kernighan'),('Mary Keller'),
  ('John Carmack'),('Erna Hoover'),('Yukihiro Matsumoto'),('Susan Kare'),('Doug Engelbart'),
  ('Elizabeth Feinler'),('Niklaus Wirth'),('Hedy Lamarr'),('Peter Norvig'),('Ruth Teitelbaum'),
  ('Alan Kay'),('Kathleen Booth'),('Leslie Lamport'),('Marlyn Meltzer'),('Butler Lampson'),
  ('Joan Clarke'),('Fred Brooks'),('Betty Holberton'),('David Patterson'),('Thelma Estrin'),
  ('John Backus'),('Sister Keller'),('Andrew Tanenbaum'),('Irma Wyman'),('Tony Hoare'),
  ('Dana Ulery'),('Jeff Dean'),('Barbara Grosz'),('Michael Stonebraker'),('Nancy Leveson')
), numbered AS (
  SELECT full_name, (row_number() OVER ())::INT AS rn FROM names
)
INSERT INTO hr.employees (full_name, email, dept_id, hired_on, status)
SELECT
  full_name,
  lower(replace(replace(full_name,' ','.'),'''','')) || '@example.com',
  CASE WHEN rn <= 24 THEN 1          -- 24 in Engineering
       WHEN rn <= 38 THEN 2          -- 14 in Sales
       WHEN rn <= 48 THEN 3          -- 10 in Marketing
       WHEN rn <= 55 THEN 4          --  7 in Finance
       ELSE 5 END,                   --  5 in People Ops
  DATE '2018-01-01' + ((rn * 47 % 2400))::INT,
  CASE WHEN rn % 13 = 0 THEN 'T' WHEN rn % 17 = 0 THEN 'L' ELSE 'A' END
FROM numbered;

-- Managers: first employee of each department manages the rest of it.
UPDATE hr.employees e SET manager_id = m.id
FROM (SELECT DISTINCT ON (dept_id) id, dept_id FROM hr.employees ORDER BY dept_id, id) m
WHERE e.dept_id = m.dept_id AND e.id <> m.id;

-- Salary history. Each employee has 1-3 rows; ONLY the newest has end_date IS NULL.
-- Trap: a naive query joining salaries without the NULL filter double-counts.
INSERT INTO hr.salaries (employee_id, amount_cents, start_date, end_date)
SELECT
  e.id,
  (base + step * 800000)::BIGINT,
  e.hired_on + (step * 400),
  CASE WHEN step < steps THEN e.hired_on + ((step + 1) * 400) ELSE NULL END
FROM hr.employees e
CROSS JOIN LATERAL (
  SELECT
    CASE e.dept_id WHEN 1 THEN 11000000 WHEN 2 THEN 8500000 WHEN 3 THEN 7800000
                   WHEN 4 THEN 9200000 ELSE 7200000 END
      + ((e.id * 37 % 55) * 100000) AS base,
    (e.id % 3) AS steps
) p
CROSS JOIN LATERAL generate_series(0, p.steps) AS step;

-- Attendance: last 90 days, weekdays only, for active employees.
INSERT INTO hr.attendance (employee_id, work_date, hours, entry_type)
SELECT e.id, d::DATE,
  CASE WHEN (e.id + d::DATE - CURRENT_DATE) % 23 = 0 THEN 0 ELSE 8 END,
  CASE WHEN (e.id + d::DATE - CURRENT_DATE) % 23 = 0 THEN 'PTO'
       WHEN (e.id + d::DATE - CURRENT_DATE) % 31 = 0 THEN 'SICK'
       ELSE 'WORK' END
FROM hr.employees e
CROSS JOIN generate_series(CURRENT_DATE - 90, CURRENT_DATE - 1, '1 day') d
WHERE e.status = 'A' AND EXTRACT(DOW FROM d) BETWEEN 1 AND 5;

INSERT INTO hr.projects (name, dept_id, budget_cents, started_on, ended_on) VALUES
  ('Platform Migration',   1, 125000000, '2025-02-01', NULL),
  ('Mobile App Rewrite',   1,  89000000, '2025-06-15', NULL),
  ('Data Warehouse',       1,  64000000, '2024-09-01', '2025-08-30'),
  ('Enterprise Expansion', 2, 110000000, '2025-01-10', NULL),
  ('Partner Programme',    2,  42000000, '2025-04-01', NULL),
  ('Brand Refresh',        3,  38000000, '2025-03-01', '2025-11-15'),
  ('Content Engine',       3,  27000000, '2025-07-01', NULL),
  ('Audit Readiness',      4,  31000000, '2025-05-01', NULL),
  ('Hiring Pipeline',      5,  19000000, '2025-02-20', NULL);

-- Fan-out trap: joining project_members multiplies employee rows.
INSERT INTO hr.project_members (project_id, employee_id, role, allocation_pct)
SELECT p.id, e.id,
  CASE WHEN e.id % 7 = 0 THEN 'Lead' ELSE 'Contributor' END,
  CASE WHEN e.id % 3 = 0 THEN 50 ELSE 100 END
FROM hr.projects p
JOIN hr.employees e ON e.dept_id = p.dept_id AND e.status = 'A'
WHERE (e.id + p.id) % 3 <> 0;
