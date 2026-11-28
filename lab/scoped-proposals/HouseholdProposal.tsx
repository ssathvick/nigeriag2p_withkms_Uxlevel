'use client';
import {FormEvent, useState} from 'react';
import {Link} from '@/i18n/navigation';

export default function HouseholdProposal({household, register}: {household: string; register: string}) {
    const [rooms, setRooms] = useState('');
    const [pending, setPending] = useState(false);
    const [reference, setReference] = useState('');
    const [message, setMessage] = useState('');
    async function submit(event: FormEvent) {
        event.preventDefault();
        if (pending || reference) return;
        setPending(true);
        setMessage('');
        try {
            const response = await fetch('/api/change-request/create', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    register_id: register, register_mnemonic: 'Household', section_register_id: register,
                    section_id: 'hh_dwelling_services', tab_id: 'household_housing_services_tab',
                    internal_record_id: household, edit_action: 'UPDATE',
                    section_records: [{internal_record_id: household, edit_action: 'UPDATE', rooms_count: Number(rooms)}]
                })
            });
            const proposal = await response.json();
            if (!response.ok || !proposal.change_request_id) throw new Error('The Registry could not confirm the proposal. Check your household assignment and retry.');
            setReference(proposal.change_request_id);
        } catch (err) {
            setMessage(err instanceof Error ? err.message : 'The Registry is unavailable. Retry this proposal.');
        } finally {
            setPending(false);
        }
    }
    return <section className="rounded-xl bg-white p-6 my-4" aria-labelledby="propose-rooms">
        <h2 id="propose-rooms" className="text-xl font-semibold">Propose a change to Rooms</h2>
        {reference ? <p role="status">Submitted for independent review. <Link href={'/change-request/'+reference}>Proposal {reference}</Link></p> :
          <form onSubmit={submit} className="flex items-end flex-wrap gap-4">
            <label>Proposed Rooms<input className="block border rounded p-2" type="number" min="1" max="99" step="1" required value={rooms} onChange={e=>setRooms(e.target.value)}/></label>
            <button disabled={pending} className="workspace-button workspace-primary" type="submit">{pending ? 'Submitting…' : 'Submit proposal'}</button>
          </form>}
        {message && <p role="alert">{message}</p>}
    </section>;
}
