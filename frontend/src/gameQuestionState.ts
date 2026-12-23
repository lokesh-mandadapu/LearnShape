export function getEmptyGameQuestionState(
  totalQuestions: number,
  availableQuestions: number,
  bankMessage: string,
): { title: string; description: string } {
  if (totalQuestions <= 0) {
    return {
      title: "No eligible source-grounded questions are available yet.",
      description: bankMessage || "Try another concept or add more relevant study material to the source.",
    };
  }
  if (availableQuestions <= 0) {
    return {
      title: `You have attempted all ${totalQuestions} available question${totalQuestions === 1 ? "" : "s"} for this concept.`,
      description: "Review the concept or choose another source. LearnShape will not silently repeat questions.",
    };
  }
  return {
    title: `${availableQuestions} question${availableQuestions === 1 ? "" : "s"} are available, but none loaded in this run.`,
    description: "Return to the arcade and retry this game to load the available questions.",
  };
}
