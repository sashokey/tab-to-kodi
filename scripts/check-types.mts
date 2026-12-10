import { readFileSync } from "node:fs"
import ts from "typescript"

for (const path of process.argv.slice(2)) {
  const source = ts.createSourceFile(path, readFileSync(path, "utf8"), ts.ScriptTarget.Latest, true)
  check(source, source)
}

function check(node: ts.Node, source: ts.SourceFile): void {
  if (node.kind === ts.SyntaxKind.AnyKeyword) {
    const { line } = source.getLineAndCharacterOfPosition(node.getStart(source))
    throw new Error(source.fileName + ":" + String(line + 1) + " uses the any type.")
  }
  node.forEachChild(child => check(child, source))
}
