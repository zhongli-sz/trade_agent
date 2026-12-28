// Original illustrations, kept inline so the directory also works offline.
const palettes = [
  ["#d9eeff", "#2058ad", "#202d48", "#ffd8b4"],
  ["#eee3ff", "#7555b4", "#512d32", "#ffccac"],
  ["#d5f3eb", "#137b73", "#222c39", "#eeb88e"],
  ["#ffead3", "#d46d36", "#673c2b", "#ffcfab"],
  ["#ffe0e9", "#b9496c", "#34243c", "#e9a47d"],
  ["#dfe4ff", "#515cc5", "#253250", "#fbd5b6"],
];
export function Portrait({
  index,
  size = 56,
}: {
  index: number;
  size?: number;
}) {
  const [bg, coat, hair, skin] = palettes[index];
  const long = [1, 3, 4].includes(index),
    glasses = [0, 4].includes(index);
  return (
    <svg width={size} height={size} viewBox="0 0 80 80" aria-hidden="true">
      <rect width="80" height="80" rx="23" fill={bg} />
      <circle cx="42" cy="36" r="31" fill="#fff" opacity=".23" />
      {long && (
        <path
          fill={hair}
          d="M19 27Q20 7 40 7Q61 7 61 32Q61 46 68 55Q61 70 40 65Q18 70 13 55Q19 49 19 27"
        />
      )}
      {index === 4 && <circle cx="48" cy="13" r="12" fill={hair} />}
      <path fill={coat} d="M9 78Q11 59 34 57H46Q69 59 71 78Z" />
      <path d="M29 58L40 78L51 58Z" fill="white" />
      <path d="M33 47V59Q40 69 47 59V47" fill={skin} />
      <path d="M33 51Q38 61 47 55V48Z" fill="#b35638" opacity=".35" />
      <path fill={hair} d="M20 33Q14 9 39 8Q65 8 60 35L54 39H23Z" />
      <g fill={skin}>
        <circle cx="22" cy="37" r="5" />
        <circle cx="58" cy="37" r="5" />
        <path d="M22 27Q40 7 58 27L56 42Q54 55 40 56Q26 55 24 42Z" />
      </g>
      <path
        fill={hair}
        d={
          [
            "M20 34Q14 27 18 17L13 13Q24 14 32 7Q47 2 54 13Q65 13 59 34L52 22Q44 28 29 24L23 35Z",
            "M20 40Q11 8 41 7Q62 8 60 40Q52 33 49 21Q41 32 21 32Z",
            "M20 33Q15 27 18 15Q24 4 40 8Q56 5 62 19L58 35L53 25Q39 20 27 24L23 35Z",
            "M20 32Q14 9 40 8Q60 7 61 33Q46 31 35 21Q29 30 20 35Z",
            "M21 34Q15 9 40 9Q64 10 59 34Q46 30 43 19Q32 33 21 34Z",
            "M20 34Q10 25 19 19Q17 8 29 10Q34 2 44 9Q58 5 60 17Q66 24 59 34L54 26Q44 29 40 24Q31 29 25 25Z",
          ][index]
        }
      />
      <g fill="none" strokeLinecap="round" stroke={hair} strokeWidth="1.7">
        <path d="M28 32q3-2 6-1m12 0q3-1 6 1" />
        <path d="M32 36v2m16-2v2" strokeWidth="2.9" />
        {glasses && (
          <>
            <circle cx="32" cy="37" r="7" />
            <circle cx="48" cy="37" r="7" />
            <path d="M39 36h2m-16-1-4-1m34 1 4-1" />
          </>
        )}
        <path d="M36 46q4 4 8 0" stroke="#a3463a" />
      </g>
      {long && (
        <g fill="#fff">
          <circle cx="21" cy="43" r="2" />
          <circle cx="59" cy="43" r="2" />
        </g>
      )}
      {index === 3 && (
        <path
          d="M18 31q-8 13 4 12l1-10h-5m44-2q8 13-4 12l-1-10h5m-1 10q0 8-12 7"
          stroke={hair}
          fill={hair}
          strokeWidth="1.6"
        />
      )}
      <path
        fill="#fff"
        opacity=".25"
        d="M30 57L24 62L29 65L26 68L39 78ZM50 57L56 62L51 65L54 68L41 78Z"
      />
    </svg>
  );
}
