import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ACCENTS } from "./labels";
import { PackDocuments } from "./PackDocuments";
import type { Claim, Documents, Signature } from "./PackDocuments";

// Invented throughout; only what the documents draw is filled in.
const evidence = [{ text: "Built a retrieval service", origin: "resume" as const, id: 1 }];
const claim = (text: string, changes: Partial<Claim> = {}): Claim => ({ text, evidence, ...changes });
const python = claim("Python");
const pack = {
  resume: {
    sections: [
      { kind: "summary", heading: "Summary", claims: [claim("Engineer who ships AI features.")], groups: [], roles: [] },
      {
        kind: "skills",
        heading: "Skills",
        claims: [],
        groups: [{ heading: claim("Languages"), claims: [python, claim("SQL")] }],
        roles: [],
      },
      {
        kind: "experience",
        heading: "Experience",
        claims: [],
        groups: [],
        roles: [
          {
            heading: claim("AI Engineer, Example Labs, 2022 – 2025"),
            lines: [claim("Led the move to a new search stack", { evidence: [], kept: true })],
          },
        ],
      },
    ],
  },
  cover_letter: { paragraphs: [[claim("I'd like to join Example Labs.")]] },
} as Documents;
const signature: Signature = { name: "Alex Example", contact: "alex@example.com", has_photo: false };

function draw(changes: { pair?: "styled" | "plain"; selected?: Claim | null; onSelect?: (claim: Claim) => void } = {}) {
  render(
    <PackDocuments
      pack={pack}
      signature={signature}
      pair={changes.pair ?? "styled"}
      accent="navy"
      selected={changes.selected ?? null}
      onSelect={changes.onSelect ?? (() => {})}
    />,
  );
  return { resume: within(screen.getByLabelText("Resume")), letter: within(screen.getByLabelText("Cover letter")) };
}

describe("PackDocuments", () => {
  it("sets only the Accent colour inline, with every fixed style in the stylesheet", () => {
    // The Accent's colours as the browser spells them, such as rgb(31, 58, 95).
    const spelled = (colour: string) => {
      const probe = document.createElement("span");
      probe.style.color = colour;
      return probe.style.color;
    };
    const accent = [ACCENTS.navy.text, ACCENTS.navy.band].map(spelled);
    const allowed = ["color", "background", "border-bottom-color"];
    for (const pair of ["styled", "plain"] as const) {
      const { container } = render(
        <PackDocuments
          pack={pack}
          signature={{ ...signature, has_photo: true }}
          pair={pair}
          accent="navy"
          selected={null}
          onSelect={() => {}}
        />,
      );
      for (const element of container.querySelectorAll<HTMLElement>("[style]")) {
        const set = Array.from({ length: element.style.length }, (_, i) => element.style[i]);
        const fixed = set.filter(
          (name) => !allowed.includes(name) || !accent.includes(element.style.getPropertyValue(name)),
        );
        expect(fixed, `${pair}: <${element.tagName.toLowerCase()} style="${element.getAttribute("style")}">`).toEqual([]);
      }
      cleanup();
    }
  });

  it("starts both documents with the name and contact line", () => {
    const { resume, letter } = draw();
    for (const document of [resume, letter]) {
      expect(document.getByText("Example")).toBeTruthy();
      expect(document.getByText("alex@example.com")).toBeTruthy();
    }
  });

  it("heads each resume section and puts a role's dates beside its title", () => {
    const { resume } = draw();
    expect(resume.getAllByRole("heading", { level: 4 }).map((heading) => heading.textContent)).toEqual([
      "Summary",
      "Skills",
      "Experience",
    ]);
    expect(resume.getByText("2022 – 2025")).toBeTruthy();
  });

  it("sets a Skill group as bullets when styled and as one line when plain", () => {
    const styled = draw().resume;
    expect(styled.getAllByRole("listitem").map((item) => item.textContent)).toContain("Python");
    cleanup();

    const plain = draw({ pair: "plain" }).resume;
    expect(plain.getByText("Languages").closest("div")!.textContent).toBe("Languages: Python, SQL");
  });

  it("labels a kept Claim on screen", () => {
    const { resume } = draw();
    expect(resume.getByText("Kept by you").parentElement!.textContent).toContain("Led the move to a new search stack");
  });

  it("signs the cover letter with the name", () => {
    const { letter } = draw();
    expect(letter.getByText("I'd like to join Example Labs.")).toBeTruthy();
    expect(letter.getByText("Alex Example")).toBeTruthy();
  });

  it("picks a Claim that's clicked, and shows the one picked", () => {
    const onSelect = vi.fn();
    const { resume } = draw({ selected: python, onSelect });

    expect(resume.getByRole("button", { name: "Python" }).getAttribute("aria-pressed")).toBe("true");
    expect(resume.getByRole("button", { name: "SQL" }).getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(resume.getByRole("button", { name: "SQL" }));
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ text: "SQL" }));
  });
});
