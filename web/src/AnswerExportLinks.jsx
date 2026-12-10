export default function AnswerExportLinks({ url }) {
  return ["md", "docx", "pdf"].map(format => (
    <a key={format} href={`${url}?format=${format}`} download>{format.toUpperCase()}</a>
  ));
}
