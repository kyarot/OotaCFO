import { describe, expect, it } from "vitest";
import { getImportMode, isAccepted } from "@/lib/import-files";

describe("file selection rules", () => {
  it("accepts only xlsx, xls and csv", () => {
    expect(isAccepted("sales.XLSX")).toBe(true);
    expect(isAccepted("old.xls")).toBe(true);
    expect(isAccepted("bank.csv")).toBe(true);
    expect(isAccepted("report.pdf")).toBe(false);
    expect(isAccepted("noextension")).toBe(false);
  });

  it("uses workbook mode for Excel files and csv mode for CSV files", () => {
    expect(getImportMode([])).toBe("none");
    expect(getImportMode(["books.xlsx"])).toBe("workbook");
    expect(getImportMode(["a.csv", "b.csv"])).toBe("csv");
    expect(getImportMode(["books.xlsx", "a.csv"])).toBe("mixed");
  });
});
