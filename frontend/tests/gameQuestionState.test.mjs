import assert from "node:assert/strict";
import test from "node:test";
import { getEmptyGameQuestionState } from "../src/gameQuestionState.ts";

test("empty bank does not claim the learner attempted questions", () => {
  assert.deepEqual(getEmptyGameQuestionState(0, 0, ""), {
    title: "No eligible source-grounded questions are available yet.",
    description: "Try another concept or add more relevant study material to the source.",
  });
});

test("bank message explains why no eligible questions are available", () => {
  assert.equal(
    getEmptyGameQuestionState(0, 0, "Generation returned no supported questions.").description,
    "Generation returned no supported questions.",
  );
});

test("all attempted state uses the actual eligible bank count", () => {
  assert.deepEqual(getEmptyGameQuestionState(3, 0, ""), {
    title: "You have attempted all 3 available questions for this concept.",
    description: "Review the concept or choose another source. LearnShape will not silently repeat questions.",
  });
});

test("available count is shown if questions exist but did not load", () => {
  assert.deepEqual(getEmptyGameQuestionState(4, 2, ""), {
    title: "2 questions are available, but none loaded in this run.",
    description: "Return to the arcade and retry this game to load the available questions.",
  });
});
