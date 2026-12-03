import { expect, test } from "vitest";
import { parseAnsi } from "./ansi";

const ESC = "\u001b[";

test("plain text is one unstyled span", () => {
  expect(parseAnsi("hello")).toEqual([{ text: "hello" }]);
});

test("colour, bold and reset", () => {
  expect(parseAnsi(`${ESC}1;31mError${ESC}0m: bad`)).toEqual([
    { text: "Error", bold: true, fg: "red" },
    { text: ": bad" },
  ]);
});

test("bright, 256 and true colour", () => {
  expect(parseAnsi(`${ESC}92mok${ESC}38;5;196mx${ESC}38;2;1;2;3my`)).toEqual([
    { text: "ok", fg: "bright-green" },
    { text: "x", fg: "#ff0000" },
    { text: "y", fg: "#010203" },
  ]);
});

test("turning one attribute off keeps the others", () => {
  expect(parseAnsi(`${ESC}1;4;34ma${ESC}22mb${ESC}39mc`)).toEqual([
    { text: "a", bold: true, underline: true, fg: "blue" },
    { text: "b", underline: true, fg: "blue" },
    { text: "c", underline: true },
  ]);
});

test("non-style control sequences are dropped", () => {
  expect(parseAnsi(`a${ESC}2Kb${ESC}1Ac`)).toEqual([{ text: "a" }, { text: "b" }, { text: "c" }]);
});
