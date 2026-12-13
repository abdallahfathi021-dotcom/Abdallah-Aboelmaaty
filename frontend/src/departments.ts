import type { Department, Stage } from "./api/types";

export interface DepartmentStages {
  department: Department;
  stages: Stage[];
}

/** Departments in the order their first stage appears on the container's path. */
export function departmentsInPathOrder(stages: Stage[]): DepartmentStages[] {
  const groups = new Map<string, DepartmentStages>();
  for (const stage of [...stages].sort((a, b) => a.sequence - b.sequence)) {
    const group = groups.get(stage.department.code) ?? { department: stage.department, stages: [] };
    group.stages.push(stage);
    groups.set(stage.department.code, group);
  }
  return [...groups.values()];
}
