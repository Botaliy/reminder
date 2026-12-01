import { describe, expect, it } from "vitest";
import { axisOf, drag, fireAt, nearEdge } from "./components/useSwipe";

describe("swipe", () => {
  it("acts past 72px, or a third of a narrow row", () => {
    expect(fireAt(360)).toBe(72);
    expect(fireAt(150)).toBe(50);
  });

  it("picks an axis only after a few px, and a tie is a scroll", () => {
    expect(axisOf(5, -3)).toBe(null);
    expect(axisOf(9, 4)).toBe("x");
    expect(axisOf(-4, 12)).toBe("y");
    expect(axisOf(10, 10)).toBe("y");
  });

  it("leaves the screen's edges to the system", () => {
    expect(nearEdge(10, 390)).toBe(true);
    expect(nearEdge(375, 390)).toBe(true);
    expect(nearEdge(200, 390)).toBe(false);
  });

  it("follows the finger and arms past the threshold", () => {
    expect(drag(40, 360, true)).toEqual({ offset: 40, side: "right", armed: false });
    expect(drag(72, 360, false)).toEqual({ offset: 72, side: "right", armed: true });
    expect(drag(-80, 360, true)).toEqual({ offset: -80, side: "left", armed: true });
    expect(drag(500, 360, true).offset).toBe(360);
    expect(drag(0, 360, true)).toEqual({ offset: 0, side: null, armed: false });
  });

  it("without a left action gives a quarter of the way, at most 24px, and never arms", () => {
    expect(drag(-40, 360, false)).toEqual({ offset: -10, side: null, armed: false });
    expect(drag(-300, 360, false)).toEqual({ offset: -24, side: null, armed: false });
  });
});
