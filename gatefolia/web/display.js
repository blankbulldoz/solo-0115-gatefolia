export const find = id => document.getElementById(id);
export const representation = version => version === 1 ? "边沿表" : "位平面";

export function note(id, message, error = false) {
  const element = find(id);
  element.textContent = message;
  element.toggleAttribute("data-error", error);
}

export function handle(id, output, runAction) {
  find(id).addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const buttons = Array.from(form.querySelectorAll("button"));
    if (buttons.some(button => button.disabled)) return;
    buttons.forEach(button => { button.disabled = true; });
    note(output, "处理中…");
    try {
      await runAction(new FormData(form), event.submitter);
    } catch (error) {
      note(output, error instanceof Error ? error.message : "操作未完成", true);
    } finally {
      buttons.forEach(button => { button.disabled = false; });
    }
  });
}
