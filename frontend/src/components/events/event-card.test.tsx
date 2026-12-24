import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { EventCard } from "@/components/events/event-card";
import type { EventItem } from "@/lib/types";

const event: EventItem = {
  id: "e1",
  headline: "Apple beats earnings expectations",
  summary: "Strong quarter driven by services.",
  url: "https://example.com/story",
  source_id: "s1",
  source_name: "Test Wire",
  published_at: new Date("2024-06-01T10:00:00Z").toISOString(),
  first_seen_at: new Date("2024-06-01T10:05:00Z").toISOString(),
  event_category: "earnings_surprise",
  country: "US",
  industries: ["Technology"],
  sentiment: "positive",
  novelty_score: 0.8,
  evidence_quality: 0.75,
  status: "processed",
  verification_status: "demo",
  is_synthetic: true,
  entities: [
    {
      id: "en1",
      instrument_id: "i1",
      role: "subject",
      relevance: 0.8,
      sentiment: "positive",
      confidence: 0.7,
      mapping_class: "DIRECT",
      evidence: { method: "test" },
      review_status: "AUTO",
      ticker: "AAPL",
      company_name: "Apple Inc.",
      exchange: "NASDAQ",
    },
  ],
  prediction_count: 2,
  evaluation_status: "pending",
  meta: {},
};

describe("EventCard", () => {
  it("renders headline, source, demo marker, entity links and prediction count", () => {
    render(
      <MemoryRouter>
        <EventCard event={event} />
      </MemoryRouter>,
    );
    const headline = screen.getByRole("link", { name: "Apple beats earnings expectations" });
    expect(headline).toHaveAttribute("href", "/events/e1");
    expect(screen.getByText("Test Wire")).toBeInTheDocument();
    expect(screen.getByText("synthetic")).toBeInTheDocument();
    expect(screen.getByText("2 predictions")).toBeInTheDocument();
    const ticker = screen.getByRole("link", { name: /AAPL/ });
    expect(ticker).toHaveAttribute("href", "/stocks/i1");
    expect(screen.getByText("Pending")).toBeInTheDocument();
  });
});
