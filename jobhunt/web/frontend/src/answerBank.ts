// The answer bank only pre-fills a box. These helpers decide what to warn about before the student
// saves a picked answer for one job; nothing here sends or fills anything.

export interface BankAnswer { id: number; title: string; text: string; companies: string[]; }

const plain = (name: string) => name.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();

// The companies a saved answer names that are not the job's own. A name that contains, or is
// contained in, the job's company name is the same company ("Acme" and "Acme Labs").
export function otherCompanies(answerCompanies: string[], jobCompany: string): string[] {
  const own = plain(jobCompany);
  return answerCompanies.filter((name) => {
    const p = plain(name);
    return p.length >= 3 && !(own && (p === own || own.includes(p) || p.includes(own)));
  });
}
