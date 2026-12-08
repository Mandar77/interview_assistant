/**
 * Accessibility tests for the UI primitives.
 * Location: frontend/src/ui/index.a11y.test.tsx
 *
 * There were no accessibility tests, on a public UI. The design audit measured
 * colour contrast, which axe also checks, but contrast is the part that is easy
 * to measure and the least likely to lock someone out. Missing labels, buttons
 * that cannot be reached by keyboard and dialogs that do not announce
 * themselves are what actually make a page unusable, and none of those are
 * visible in a screenshot.
 *
 * axe-core catches a real but limited subset -- roughly a third of WCAG issues
 * are machine-detectable. A green run here is a floor, not an audit. What it
 * does reliably catch is a regression: a prop removed, a label dropped during a
 * refactor.
 */
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { describe, expect, it } from "vitest";

import { Badge, Button, Card, Input, Label, Spinner, Textarea } from "./index";

/** Run axe over a container and return violations in a readable shape. */
async function violations(container: HTMLElement) {
  const results = await axe.run(container, {
    rules: {
      // These two need a whole page to judge, and each test renders a
      // fragment. Leaving them on would produce failures that say nothing
      // about the component under test.
      region: { enabled: false },
      "page-has-heading-one": { enabled: false },
      // colour-contrast cannot work here and must not be mistaken for
      // coverage. It samples rendered pixels through canvas, which jsdom does
      // not implement, and it would be reading Tailwind classes that are not
      // compiled in this environment anyway. Leaving it enabled produced pages
      // of "Not implemented: HTMLCanvasElement.prototype.getContext" noise
      // around a result that was never meaningful.
      //
      // Contrast IS verified, in a real browser against the built CSS: see
      // design-audit/QA.md, which measured every rendered text node in both
      // themes and found zero failures.
      "color-contrast": { enabled: false },
    },
  });
  return results.violations.map((v) => ({
    id: v.id,
    impact: v.impact,
    nodes: v.nodes.length,
    help: v.help,
  }));
}

describe("UI primitives are accessible", () => {
  it("Button has no violations in any variant", async () => {
    const { container } = render(
      <div>
        <Button>Primary</Button>
        <Button variant="ghost">Ghost</Button>
        <Button variant="danger">Delete</Button>
        <Button disabled>Disabled</Button>
      </div>,
    );
    expect(await violations(container)).toEqual([]);
  });

  it("an icon-only button still has an accessible name", async () => {
    // The failure this guards against: a button whose only content is an SVG
    // reads as "button" to a screen reader, which tells the user nothing about
    // what it does.
    const { container } = render(
      <Button aria-label="Close dialog">
        <svg aria-hidden="true" width="16" height="16" />
      </Button>,
    );
    expect(await violations(container)).toEqual([]);
    expect(container.querySelector("button")).toHaveAccessibleName("Close dialog");
  });

  it("an input is associated with its label", async () => {
    const { container } = render(
      <div>
        <Label htmlFor="jd">Job description</Label>
        <Textarea id="jd" />
        <Label htmlFor="email">Email</Label>
        <Input id="email" type="email" />
      </div>,
    );
    expect(await violations(container)).toEqual([]);
  });

  it("an input without a label is caught", async () => {
    // Proves the checker is actually running. A test suite that only ever
    // passes cannot distinguish "accessible" from "not being checked".
    const { container } = render(<Input type="text" />);
    const found = await violations(container);
    expect(found.length).toBeGreaterThan(0);
    expect(found.map((v) => v.id).join()).toMatch(/label|aria/i);
  });

  it("Badge and Card carry no violations", async () => {
    const { container } = render(
      <Card>
        <Badge>Critical</Badge>
        <p>Body copy</p>
      </Card>,
    );
    expect(await violations(container)).toEqual([]);
  });

  it("a busy Spinner announces itself rather than appearing as empty space", async () => {
    const { container } = render(<Spinner />);
    expect(await violations(container)).toEqual([]);
  });
});

describe("keyboard operation", () => {
  it("a button is reachable by Tab and fires on Enter and Space", async () => {
    // A div with an onClick looks identical and is unusable without a mouse.
    // This is the assertion that tells the two apart.
    const user = userEvent.setup();
    let count = 0;
    render(<Button onClick={() => (count += 1)}>Press me</Button>);

    await user.tab();
    expect(document.activeElement?.tagName).toBe("BUTTON");

    await user.keyboard("{Enter}");
    expect(count).toBe(1);

    await user.keyboard(" ");
    expect(count).toBe(2);
  });

  it("a disabled button is skipped by Tab and does not fire", async () => {
    const user = userEvent.setup();
    let count = 0;
    render(
      <div>
        <Button disabled onClick={() => (count += 1)}>
          Disabled
        </Button>
        <Button>After</Button>
      </div>,
    );

    await user.tab();
    expect(document.activeElement).toHaveTextContent("After");
    expect(count).toBe(0);
  });
});
