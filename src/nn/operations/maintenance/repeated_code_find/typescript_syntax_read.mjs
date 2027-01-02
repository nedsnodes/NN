// Print the syntax of TypeScript and JavaScript files as JSON, for typescript_syntax_read.py.
// Usage: node typescript_syntax_read.mjs TYPESCRIPT_PACKAGE < a JSON list of absolute paths
// Output: for each path {functions: [{name, line, end, shape}], statement_lists: [{function, statements: [{line, end, shape, calls}]}]}
// As in repeated_code.py, types, parentheses and braces don't count, nor names of variables. A shape in functions also names what is called,
// each attribute and each key; a shape in statement_lists has only the kinds of node.

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const load = (file) => import(pathToFileURL(join(process.argv[2], "dist", file)).href);
const { API } = await load("api/sync/api.js");
const { SyntaxKind } = await load("ast/index.js");
const { isTypeNode } = await load("ast/is.js");

const KIND_NAMES = new Map();
for (const [name, number] of Object.entries(SyntaxKind)) {
  if (typeof number === "number" && !KIND_NAMES.has(number) && !/^(First|Last)/.test(name)) KIND_NAMES.set(number, name);
}
const FUNCTIONS = new Set(["FunctionDeclaration", "FunctionExpression", "ArrowFunction", "MethodDeclaration", "Constructor", "GetAccessor", "SetAccessor"]);
const CONSTANTS = new Set(["StringLiteral", "NumericLiteral", "BigIntLiteral", "NoSubstitutionTemplateLiteral", "RegularExpressionLiteral", "TrueKeyword", "FalseKeyword", "NullKeyword", "JsxText"]);
// Nodes that say nothing by themselves: what is in them counts as if it stood in their place.
const TRANSPARENT = new Set(["Block", "ParenthesizedExpression", "NonNullExpression", "AsExpression", "SatisfiesExpression", "VariableStatement", "VariableDeclarationList", "JsxExpression", "CaseBlock"]);
const LEFT_OUT = new Set(["InterfaceDeclaration", "TypeAliasDeclaration", "TypeParameter", "EndOfFile", "EmptyStatement", "ExclamationToken", "EqualsGreaterThanToken"]);
const NAMED_BY_KEY = new Set(["PropertyAssignment", "JsxAttribute", "MethodDeclaration", "PropertyDeclaration", "GetAccessor", "SetAccessor"]);
const CALLS = new Set(["CallExpression", "NewExpression", "JsxOpeningElement", "JsxSelfClosingElement"]);

const kindOf = (node) => KIND_NAMES.get(node.kind) ?? `Kind${node.kind}`;
const textOf = (node) => node?.text ?? node?.escapedText ?? "?";
const isLeftOut = (node) => LEFT_OUT.has(kindOf(node)) || isTypeNode(node) || (kindOf(node) === "JsxText" && !textOf(node).trim());

function childrenOf(node) {
  const children = [];
  const nameInToken = kindOf(node) === "PropertyAccessExpression" || NAMED_BY_KEY.has(kindOf(node)) ? node.name : undefined;
  node.forEachChild((child) => {
    if (child !== nameInToken && !isLeftOut(child)) children.push(child);
  });
  return children;
}

function nameOfCalled(node) {
  let called = node.expression ?? node.tagName;
  while (called && TRANSPARENT.has(kindOf(called))) called = called.expression;
  if (!called) return "?";
  if (kindOf(called) === "PropertyAccessExpression") return textOf(called.name);
  return kindOf(called) === "Identifier" ? textOf(called) : "?";
}

function kindWithOperator(node) {
  if (CONSTANTS.has(kindOf(node))) return "Constant";
  return typeof node.operator === "number" ? `${kindOf(node)}${KIND_NAMES.get(node.operator)}` : kindOf(node);
}

function kindWithNames(node) {
  const kind = kindWithOperator(node);
  if (kindOf(node) === "PropertyAccessExpression") return `${kind}.${textOf(node.name)}`;
  if (NAMED_BY_KEY.has(kindOf(node))) return `${kind}:${textOf(node.name)}`;
  const isPlainCall = CALLS.has(kindOf(node)) && kindOf(node.expression ?? node.tagName) === "Identifier";
  return isPlainCall ? `${kind}:${nameOfCalled(node)}` : kind;
}

// Whether node is y in x => y, which counts as x => { return y; }.
const isReturnedByArrow = (node, parent) => kindOf(parent) === "ArrowFunction" && node === parent.body && kindOf(node) !== "Block";

function listShape(functionNode) {
  const shape = [];
  const add = (node, parent) => {
    if (isReturnedByArrow(node, parent)) shape.push("ReturnStatement");
    if (!TRANSPARENT.has(kindOf(node))) shape.push(kindWithNames(node));
    childrenOf(node).forEach((child) => add(child, node));
  };
  add(functionNode.body, functionNode);
  return shape;
}

const syntaxByNode = new Map();
function findSyntax(node) {
  if (!syntaxByNode.has(node)) {
    const children = childrenOf(node);
    const shapes = children.map((child) => (isReturnedByArrow(child, node) ? `ReturnStatement(${findSyntax(child).shape})` : findSyntax(child).shape));
    const inside = shapes.filter(Boolean).join(",");
    const calls = new Set(children.flatMap((child) => [...findSyntax(child).calls]));
    if (CALLS.has(kindOf(node))) calls.add(nameOfCalled(node));
    syntaxByNode.set(node, { shape: TRANSPARENT.has(kindOf(node)) ? inside : `${kindWithOperator(node)}(${inside})`, calls });
  }
  return syntaxByNode.get(node);
}

function nameOfFunction(node, parents) {
  if (node.name) return textOf(node.name);
  if (kindOf(node) === "Constructor") return "constructor";
  const holder = parents.findLast((parent) => !TRANSPARENT.has(kindOf(parent)) || kindOf(parent) === "Block");
  if (holder && CALLS.has(kindOf(holder))) return `${nameOfCalled(holder)}_callback`.replace("?_", "");
  return holder?.name && kindOf(holder) !== "PropertyAccessExpression" ? textOf(holder.name) : "anonymous";
}

function readFile(file) {
  const lineAt = (position) => file.getLineAndCharacterOfPosition(position).line + 1;
  const linesOf = (node) => ({ line: lineAt(node.getStart(file)), end: lineAt(node.end) });
  const functions = [];
  const statementLists = [];
  const timesSeen = new Map();
  const walk = (node, name, inFunction, parents) => {
    const isFunction = FUNCTIONS.has(kindOf(node));
    if (isFunction || kindOf(node).startsWith("Class")) {
      const ownName = isFunction ? nameOfFunction(node, parents) : textOf(node.name);
      name = name ? `${name}.${ownName}` : ownName;
    }
    if (isFunction && node.body) {
      const times = (timesSeen.get(name) ?? 0) + 1;
      timesSeen.set(name, times);
      inFunction = times > 1 ? `${name}#${times}` : name;
      functions.push({ name: inFunction, ...linesOf(node), shape: listShape(node) });
    }
    if (node.statements && node !== file) {
      const statements = [...node.statements].filter((statement) => !isLeftOut(statement));
      statementLists.push({
        function: inFunction,
        statements: statements.map((statement) => ({ ...linesOf(statement), shape: findSyntax(statement).shape, calls: [...findSyntax(statement).calls] })),
      });
    }
    node.forEachChild((child) => walk(child, name, inFunction, [...parents, node]));
  };
  walk(file, "", "(top level)", []);
  return { functions, statement_lists: statementLists };
}

const api = new API();
const syntax = {};
for (const path of JSON.parse(readFileSync(0, "utf8"))) {
  syntax[path] = readFile(api.createSourceFile(path, readFileSync(path, "utf8")).sourceFile);
}
api.close();
process.stdout.write(JSON.stringify(syntax));
