import { describe, expect, it } from "vitest";

import { newPasswordProblem, passwordLength } from "./passwordPolicy";

const short = "The password must have at least 8 characters.";
const long = "The password must have at most 200 characters.";
const check = (password: string) => newPasswordProblem(password, password);

describe("password length, counted like the API (code points)", () => {
  it("counts an emoji once, as Python's len does", () => {
    expect("😀".length).toBe(2);
    expect(passwordLength("😀")).toBe(1);
  });

  it("blocks four emoji: 8 UTF-16 units but only 4 characters", () => {
    expect(check("😀😀😀😀")).toBe(short);
  });

  it("accepts 199 letters and an emoji: 201 UTF-16 units but 200 characters", () => {
    expect(check("a".repeat(199) + "😀")).toBe("");
  });

  it("blocks 201 characters", () => {
    expect(check("a".repeat(200) + "😀")).toBe(long);
  });

  it("keeps the plain ASCII bounds and the confirmation check", () => {
    expect(check("a".repeat(7))).toBe(short);
    expect(check("a".repeat(8))).toBe("");
    expect(check("a".repeat(200))).toBe("");
    expect(check("a".repeat(201))).toBe(long);
    expect(newPasswordProblem("a".repeat(8), "b".repeat(8))).toBe("The two passwords are different.");
  });
});
