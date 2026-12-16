// Stopwords and tokenization (pure, no browser APIs).

export const STOPWORDS = new Set(
  `
the is and to of a in it you that he was for on are as with his they i at be this have from or one had by
word but not what all were we when your can said there use an each which she do how their will up other about
out many then them these so some her would make like him into time has look two more write go see number no way
could people my than first water been call who oil its now find long down day did get come made may part over new
sound take only little work know place year live me back give most very after thing our just name good sentence
man think say great where help through much before line right too mean old any same tell boy follow came want show
also around form three small set put end does another well large must big even such because turn here why ask went
men read need land different home us move try kind hand picture again change off play spell air away animal house
point page letter mother answer found study still learn should world high every near add food between own below
country plant last school father keep tree never start city earth eye light thought head under story saw left few
while along might close something seem next hard open example begin life always those both paper together got group
often run
yang dengan untuk ini itu dan di ke dari ada atau juga saya kamu dia mereka kita akan sudah tidak bukan sangat bisa
para dalam pada saat karena jadi kalau ketika setelah sebelum masih saja saja hanya karena sehingga maka serta
 `
    .trim()
    .split(/\s+/),
);

const URL_RE = /https?:\/\/\S+|www\.\S+/gi;
const MENTION_RE = /@[\p{L}\p{N}_]+/gu;
const EMOJI_RE = /[\u{1F000}-\u{1FAFF}\u2600-\u27BF\u2B00-\u2BFF\uFE0F]+/gu;
const PUNCT_RE = /[^\p{L}\p{N}\s]+/gu;

export function tokenizeWords(text) {
  if (!text) return [[], []];
  const emojis = text.match(EMOJI_RE) || [];
  const cleaned = String(text)
    .replace(URL_RE, " ")
    .replace(MENTION_RE, " ")
    .replace(EMOJI_RE, " ")
    .replace(PUNCT_RE, " ");
  const words = [];
  for (const token of cleaned.toLowerCase().split(/\s+/)) {
    const t = token.trim();
    if (t.length < 3 || STOPWORDS.has(t)) continue;
    words.push(t);
  }
  return [words, emojis];
}
