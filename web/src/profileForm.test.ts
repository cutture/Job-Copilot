import { describe, expect, it } from "vitest";
import { fromForm, toForm } from "./Profile";
import type { ProfileData } from "./Profile";

// An invented Profile, written as the server returns it.
const profile: ProfileData = {
  resume_filename: null,
  resume_text: null,
  extraction_status: null,
  name: "Alex Example",
  contact: "alex@example.com",
  work_authorization: "Citizen",
  lives_in: "Example City",
  education: "BSc Computer Science",
  languages: ["English", "Spanish"],
  seniority: "senior",
  roles: ["AI Engineer", "ML Engineer"],
  work_type: "employment",
  min_pay: [{ currency: "USD", yearly: 120000, hourly: null }],
  location_arrangements: ["remote", "hybrid"],
  location_places: ["Example City", "Sample Town"],
  search_window_days: 15,
  accent_colour: "navy",
  custom_sections: ["Talks"],
  show_photo: false,
  has_photo: false,
  photo_from_resume: false,
  github_username: null,
  resume_reader: null,
  evidence: [],
};
const form = toForm(profile);

describe("fromForm", () => {
  it("gives back a Profile's editable fields after reading it into the form", () => {
    expect(fromForm(form)).toEqual({
      name: profile.name,
      contact: profile.contact,
      work_authorization: profile.work_authorization,
      lives_in: profile.lives_in,
      education: profile.education,
      languages: profile.languages,
      seniority: profile.seniority,
      roles: profile.roles,
      work_type: profile.work_type,
      min_pay: profile.min_pay,
      location_arrangements: profile.location_arrangements,
      location_places: profile.location_places,
      search_window_days: profile.search_window_days,
      accent_colour: profile.accent_colour,
      custom_sections: profile.custom_sections,
      show_photo: profile.show_photo,
    });
  });

  it("trims text, saving blank text as unknown and dropping empty list items", () => {
    const saved = fromForm({ ...form, name: "  Alex Example  ", contact: "   ", seniority: "", languages: " English , , Spanish " });
    expect(saved.name).toBe("Alex Example");
    expect(saved.contact).toBeNull();
    expect(saved.seniority).toBeNull();
    expect(saved.languages).toEqual(["English", "Spanish"]);
  });

  it("reads numbers, falling back to 15 days for a blank or zero Search Window", () => {
    expect(fromForm({ ...form, search_window_days: "30" }).search_window_days).toBe(30);
    expect(fromForm({ ...form, search_window_days: "" }).search_window_days).toBe(15);
    expect(fromForm({ ...form, search_window_days: "0" }).search_window_days).toBe(15);
  });

  it("drops blank Minimum Pay rows and upper-cases the currency", () => {
    const saved = fromForm({
      ...form,
      min_pay: [
        { currency: " eur ", yearly: "", hourly: " 60 " },
        { currency: "", yearly: "  ", hourly: "" },
      ],
    });
    expect(saved.min_pay).toEqual([{ currency: "EUR", yearly: null, hourly: 60 }]);
  });

  it("keeps the Location Preference's arrangements and splits the countries or cities it lists", () => {
    const saved = fromForm({ ...form, location_arrangements: ["on_site"], location_places: "Example City,  Sample Town ," });
    expect(saved.location_arrangements).toEqual(["on_site"]);
    expect(saved.location_places).toEqual(["Example City", "Sample Town"]);
  });

  it("trims Resume section headings and drops blank ones", () => {
    expect(fromForm({ ...form, custom_sections: ["  Talks ", "   ", "Patents"] }).custom_sections).toEqual(["Talks", "Patents"]);
  });
});
