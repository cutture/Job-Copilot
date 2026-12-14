// The ids of the elements scrolled into view, in order; jsdom has no scrollIntoView of its own.
export function watchScrolls(): string[] {
  const scrolled: string[] = [];
  Element.prototype.scrollIntoView = function (this: Element) {
    scrolled.push(this.id);
  };
  return scrolled;
}
