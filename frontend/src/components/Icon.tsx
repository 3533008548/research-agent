const paths = {
  left: "M14.5 5 8 12l6.5 7",
  right: "M9.5 5 16 12l-6.5 7",
  minus: "M5 12h14",
  plus: "M5 12h14M12 5v14",
  close: "m6 6 12 12m0-12L6 18",
  translate: "M2 6h12M8 3v3m3 0c-.7 5-4 9-9 11M5 9q1.5 4 6 6m1 6 5-12 5 12m-8-4h6",
  cursor: "M5 3 20 13l-7 1 3 6-3 1-3-6-5 5Z",
  crop: "M3 9V5a2 2 0 0 1 2-2h4M15 3h4a2 2 0 0 1 2 2v4m0 6v4a2 2 0 0 1-2 2h-4m-6 0H5a2 2 0 0 1-2-2v-4M8 10h8M8 14h5",
  search: "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0ZM16 16l5 5",
  note: "M13 4H5a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8M10 14l1-4 8-8 3 3-8 8-4 1ZM17 4l3 3",
  page: "M13.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6.5-6Zm0 0v6H20M8 13h8M8 17h5",
  book: "M12 6C9 4.4 6 4 2 5v14c4-1 7-.6 10 1 3-1.6 6-2 10-1V5c-4-1-7-.6-10 1v14",
  clip: "M20.5 10.7 11 20.2a5.6 5.6 0 0 1-7.9-7.9L13 2.4a3.8 3.8 0 0 1 5.4 5.4l-9.9 9.9a2 2 0 1 1-2.8-2.8l9-9",
  chat: "M21 11.6c0 5-4 8.9-9 8.9a9.8 9.8 0 0 1-4.4-1L3 21l1.25-4.7A8.45 8.45 0 0 1 3 11.6a9 9 0 0 1 18 0Z",
  up: "M12 20V4m-7 7 7-7 7 7",
  activity: "M2 12h5l3.5-9 4 18 3-9H22",
  annotate: "M7 5h10a4 4 0 0 1 4 4v6a3 3 0 0 1-3 3H9l-6 3V9a4 4 0 0 1 4-4ZM12 8v7m-3.5-3.5h7",
  width: "M3 4v16M21 4v16M6 12h12m-9-3-3 3 3 3m6-6 3 3-3 3",
  calendar: "M6 5h12a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V8a3 3 0 0 1 3-3ZM7 3v4m10-4v4M3 10h18M7 14h2m3 0h2m-7 3h2",
  clock: "M3 4v5h5M3.5 8A9 9 0 1 1 3 15M12 7v5l3 2",
  quote: "M9 6H5a2 2 0 0 0-2 2v5h5q0 3-4 5M21 6h-4a2 2 0 0 0-2 2v5h5q0 3-4 5",
  chevron: "m6 9 6 6 6-6",
  delete: "M3 6h18M9 6V3h6v3m4 0-1 14H6L5 6m5 4v6m4-6v6",
  compare: "M2 4h8v16H2zM14 4h8v16h-8zM5 8h2m10 0h2M5 12h2m10 0h2",
  flask: "M8 3h8m-6 0v6l-6 10a1.5 1.5 0 0 0 1.4 2h13.2a1.5 1.5 0 0 0 1.4-2L14 9V3M7 14h10",
  home: "m3 10 9-7 9 7v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1ZM9 21v-8h6v8",
  settings: "m9.5 3-.6 2.2-1.6.9-2.2-.6-2.5 4.3 1.6 1.6v1.8l-1.6 1.6 2.5 4.3 2.2-.6 1.6.9.6 2.2h5l.6-2.2 1.6-.9 2.2.6 2.5-4.3-1.6-1.6v-1.8l1.6-1.6-2.5-4.3-2.2.6-1.6-.9-.6-2.2ZM15 12.3a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
};

export function Icon({ name, size = 18 }: { name: keyof typeof paths; size?: number }) {
  return (
    <svg className="ui-icon" aria-hidden="true" width={size} height={size} viewBox="0 0 24 24"
      fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" strokeWidth={name === "up" ? 2.1 : 1.65}>
      <path d={paths[name]} />
    </svg>
  );
}

export function BrandMark() {
  return (
    <svg className="brand-mark" viewBox="0 0 38 38" aria-hidden="true" fill="none"
      stroke="currentColor" strokeWidth="2.6" strokeLinejoin="round" strokeLinecap="round">
      <path d="M2 22 18 30.6 36 21M2 16.6 18 25.2 36 16" />
      <path fill="currentColor" strokeWidth="1.6" d="M2 11 19.8 2.6 36 10 18 19.8Z" />
    </svg>
  );
}
