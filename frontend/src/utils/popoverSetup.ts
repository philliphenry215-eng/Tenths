/**
 * Progressive enhancement setup for native Popover API + Interest Invokers (`interestfor`)
 * following modern-web-guidance `interest-triggered-tooltips` rules.
 */

let initialized = false;
const ownedTriggers = new WeakSet<Element>();

function getTriggerLabel(el: Element): string {
  const ariaLabel = el.getAttribute("aria-label");
  if (ariaLabel) return ariaLabel.trim();
  return (el.textContent ?? "").replace(/\s+/g, " ").trim();
}

export function syncPopoverAria(root: ParentNode = document): void {
  const triggers = root.querySelectorAll("[interestfor]");
  for (const trigger of triggers) {
    const targetId = trigger.getAttribute("interestfor");
    if (!targetId) continue;
    const hint = document.getElementById(targetId);
    if (!hint || hint.getAttribute("popover") !== "hint") continue;

    const hintText = (hint.textContent ?? "").replace(/\s+/g, " ").trim();
    const triggerName = getTriggerLabel(trigger);

    if (hintText && hintText === triggerName) {
      continue;
    }
    if (!hint.hasAttribute("role")) {
      hint.setAttribute("role", "tooltip");
    }

    if (!triggerName && !trigger.hasAttribute("aria-labelledby")) {
      trigger.setAttribute("aria-labelledby", targetId);
    } else if (trigger.hasAttribute("popovertarget")) {
      if (!trigger.hasAttribute("aria-expanded")) {
        trigger.setAttribute("aria-expanded", String(hint.matches(":popover-open")));
        ownedTriggers.add(trigger);
      }
    } else if (!trigger.hasAttribute("aria-describedby")) {
      trigger.setAttribute("aria-describedby", targetId);
    }
  }
}

export async function initPopoverEnhancements(): Promise<void> {
  if (initialized || typeof window === "undefined") return;
  initialized = true;

  syncPopoverAria(document);

  // Sync aria-expanded for toggletips via capturing toggle listener
  document.addEventListener(
    "toggle",
    (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement) || !target.id) return;
      const isOpen = target.matches(":popover-open") || target.classList.contains(":popover-open");
      const triggers = document.querySelectorAll(`[interestfor="${CSS.escape(target.id)}"]`);
      for (const trigger of triggers) {
        if (ownedTriggers.has(trigger)) {
          trigger.setAttribute("aria-expanded", String(isOpen));
        }
      }
    },
    true
  );

  // Upgrade popover="hint" toggletips to popover="auto" on open when hint is unsupported
  const probe = document.createElement("div");
  probe.setAttribute("popover", "hint");
  if ((probe as unknown as { popover?: string }).popover !== "hint") {
    document.addEventListener(
      "beforetoggle",
      (event) => {
        const target = event.target;
        const newState = (event as unknown as { newState?: string }).newState;
        if (!(target instanceof HTMLElement) || !target.id) return;
        const isToggletip =
          target.getAttribute("popover") === "hint" &&
          Boolean(document.querySelector(`[popovertarget="${CSS.escape(target.id)}"]`));
        if (newState === "open" && isToggletip) {
          target.setAttribute("popover", "auto");
        }
      },
      true
    );
  }

  // Conditionally load Popover & Interest Invoker polyfills only when native support is absent
  if (!Object.hasOwn(HTMLElement.prototype, "popover")) {
    await import("@oddbird/popover-polyfill");
  }
  if (!("interestForElement" in HTMLButtonElement.prototype)) {
    await import("interestfor");
  }
}
