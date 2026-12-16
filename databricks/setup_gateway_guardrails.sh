#!/usr/bin/env bash
# Attach scoped guardrails; existing policy names are not overwritten.
set -euo pipefail

profile=${1:?Usage: setup_gateway_guardrails.sh PROFILE AGENT_MODEL_SERVICE SAFETY_EVALUATOR_MODEL_SERVICE}
service=${2:?Supply the three-part agent model service name}
evaluator=${3:?Supply the three-part safety evaluator model service name}
cli=(databricks policies)
flags=(--profile "$profile" -o json)

attachments() {
    local name=$1 rank=$2 builtin=$3 extra=$4
    jq -n --arg name "$name" --arg service "$service" --argjson rank "$rank" \
        --argjson builtin "$builtin" --argjson extra "$extra" '{
        name: $name, on_securable_type: "MODEL_SERVICE", on_securable_fullname: $service,
        for_securable_type: "MODEL_SERVICE", policy_type: "POLICY_TYPE_SERVICE",
        to_principals: ["account users"],
        service: ({builtin: $builtin, mode: "ENFORCE", rank: $rank,
                   phases: ["PRE_CALL", "POST_CALL"]} + $extra)
    }'
}

for name in hotel_block_sensitive_data hotel_block_unsafe_content; do
    if [[ "$name" == hotel_block_sensitive_data ]]; then
        payload=$(attachments "$name" 10 '{"sensitive_data": {"action": "BLOCK", "classifiers": [
          {"classifier_name": "classifiers/system.data_classification.us_ssn"},
          {"classifier_name": "classifiers/system.data_classification.credit_card"}
        ]}}' '{}')
    else
        builtin=$(jq -n --arg evaluator "model-services/$evaluator" \
            '{llm_judge: {guardrail: "UNSAFE_CONTENT", model_service_name: $evaluator}}')
        payload=$(attachments "$name" 20 "$builtin" '{"conversation_window": {"max_turns": 1}}')
    fi
    if live=$("${cli[@]}" get-policy MODEL_SERVICE "$service" "$name" "${flags[@]}" 2>&1); then
        jq -e --argjson expected "$payload" 'contains($expected)' <<<"$live" >/dev/null || {
            printf 'Policy %s already exists with different settings; review before updating.\n' "$name" >&2
            exit 1
        }
    elif [[ "$live" == "Error: ABAC Policy '$name' does not exist." ]]; then
        "${cli[@]}" create-policy --json "$payload" "${flags[@]}" >/dev/null
    else
        printf '%s\n' "$live" >&2
        exit 1
    fi
    printf '%s\n' "$name"
done
